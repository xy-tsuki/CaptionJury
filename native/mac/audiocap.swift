// 实时转写在 Mac 上的录音辅助程序（core/live_audio.py 的 MacCapture 调用）。
//
//   audiocap list            打印 JSON：麦克风（输入设备）和系统声音
//   audiocap mic <UID|default>  录一个输入设备
//   audiocap system          录系统声音（macOS 14.2 起的 Core Audio Process Tap，不用装虚拟声卡）
//
// 录音时 stderr 先打一行 "rate <采样率>"，之后 stdout 持续输出 16 位单声道 PCM（设备原始采样率，
// 重采样在 Python 里用 audioop.ratecv 做，和 Windows 一样）。stdin 关掉或收到 SIGTERM 就清理退出。
// 权限：麦克风要「麦克风」权限，系统声音要「系统录音」权限，都记在启动它的程序（终端或打包后的 App）名下。
import AudioToolbox
import CoreAudio
import Foundation

func fail(_ msg: String) -> Never {
    FileHandle.standardError.write(("error " + msg + "\n").data(using: .utf8)!)
    exit(1)
}

func addr(_ sel: AudioObjectPropertySelector, _ scope: AudioObjectPropertyScope = kAudioObjectPropertyScopeGlobal) -> AudioObjectPropertyAddress {
    AudioObjectPropertyAddress(mSelector: sel, mScope: scope, mElement: kAudioObjectPropertyElementMain)
}

func getString(_ obj: AudioObjectID, _ sel: AudioObjectPropertySelector) -> String? {
    var a = addr(sel)
    var value: Unmanaged<CFString>?
    var size = UInt32(MemoryLayout<Unmanaged<CFString>?>.size)
    guard AudioObjectGetPropertyData(obj, &a, 0, nil, &size, &value) == noErr, let v = value else { return nil }
    return v.takeRetainedValue() as String
}

func getDevice(_ sel: AudioObjectPropertySelector) -> AudioDeviceID {
    var a = addr(sel)
    var id = AudioDeviceID(0)
    var size = UInt32(MemoryLayout<AudioDeviceID>.size)
    AudioObjectGetPropertyData(AudioObjectID(kAudioObjectSystemObject), &a, 0, nil, &size, &id)
    return id
}

func allDevices() -> [AudioDeviceID] {
    var a = addr(kAudioHardwarePropertyDevices)
    var size = UInt32(0)
    AudioObjectGetPropertyDataSize(AudioObjectID(kAudioObjectSystemObject), &a, 0, nil, &size)
    var ids = [AudioDeviceID](repeating: 0, count: Int(size) / MemoryLayout<AudioDeviceID>.size)
    AudioObjectGetPropertyData(AudioObjectID(kAudioObjectSystemObject), &a, 0, nil, &size, &ids)
    return ids
}

func inputChannels(_ dev: AudioDeviceID) -> Int {
    var a = addr(kAudioDevicePropertyStreamConfiguration, kAudioObjectPropertyScopeInput)
    var size = UInt32(0)
    guard AudioObjectGetPropertyDataSize(dev, &a, 0, nil, &size) == noErr, size > 0 else { return 0 }
    let raw = UnsafeMutableRawPointer.allocate(byteCount: Int(size), alignment: 16)
    defer { raw.deallocate() }
    guard AudioObjectGetPropertyData(dev, &a, 0, nil, &size, raw) == noErr else { return 0 }
    let list = UnsafeMutableAudioBufferListPointer(raw.assumingMemoryBound(to: AudioBufferList.self))
    return list.reduce(0) { $0 + Int($1.mNumberChannels) }
}

func nominalRate(_ dev: AudioObjectID) -> Double {
    var a = addr(kAudioDevicePropertyNominalSampleRate)
    var rate = Float64(0)
    var size = UInt32(MemoryLayout<Float64>.size)
    AudioObjectGetPropertyData(dev, &a, 0, nil, &size, &rate)
    return rate
}

func list() {
    let def = getDevice(kAudioHardwarePropertyDefaultInputDevice)
    var mics: [[String: Any]] = []
    for d in allDevices() where inputChannels(d) > 0 {
        guard let uid = getString(d, kAudioDevicePropertyDeviceUID) else { continue }
        // 自己建的私有聚合设备不列出（正常情况下录完就删了）
        if uid.hasPrefix("CaptionJuryTap") { continue }
        mics.append(["index": uid, "name": getString(d, kAudioObjectPropertyName) ?? uid, "default": d == def])
    }
    mics.sort { ($0["default"] as! Bool) && !($1["default"] as! Bool) }
    let out = getDevice(kAudioHardwarePropertyDefaultOutputDevice)
    let outName = getString(out, kAudioObjectPropertyName) ?? ""
    let loop: [[String: Any]] = [["index": "system", "name": outName.isEmpty ? "系统声音" : "系统声音（\(outName)）", "default": true]]
    let data = try! JSONSerialization.data(withJSONObject: ["mic": mics, "loop": loop])
    FileHandle.standardOutput.write(data)
}

// ---------- 录音 ----------
var cleanups: [() -> Void] = []

func finish() -> Never {
    for c in cleanups.reversed() { c() }
    exit(0)
}

let out = FileHandle.standardOutput

/// 把 IOProc 拿到的 Float32 输入（交错或不交错都行）混成单声道 16 位，写到 stdout。
func emit(_ input: UnsafePointer<AudioBufferList>) {
    let list = UnsafeMutableAudioBufferListPointer(UnsafeMutablePointer(mutating: input))
    var frames = 0
    var total = 0
    for b in list where b.mNumberChannels > 0 {
        frames = max(frames, Int(b.mDataByteSize) / 4 / Int(b.mNumberChannels))
        total += Int(b.mNumberChannels)
    }
    if frames == 0 || total == 0 { return }
    var mono = [Float](repeating: 0, count: frames)
    for b in list where b.mNumberChannels > 0 {
        guard let p = b.mData?.assumingMemoryBound(to: Float.self) else { continue }
        let ch = Int(b.mNumberChannels)
        let n = Int(b.mDataByteSize) / 4 / ch
        for i in 0..<min(n, frames) {
            for c in 0..<ch { mono[i] += p[i * ch + c] }
        }
    }
    var pcm = [Int16](repeating: 0, count: frames)
    let scale = 32767 / Float(total)
    for i in 0..<frames { pcm[i] = Int16(max(-32767, min(32767, mono[i] * scale))) }
    pcm.withUnsafeBytes { raw in
        do { try out.write(contentsOf: Data(raw)) } catch { finish() }  // Python 那边关掉了管道
    }
}

func run(device: AudioDeviceID, rate: Double) {
    let queue = DispatchQueue(label: "audiocap")
    var proc: AudioDeviceIOProcID?
    let err = AudioDeviceCreateIOProcIDWithBlock(&proc, device, queue) { _, input, _, _, _ in emit(input) }
    guard err == noErr, let p = proc else { fail("打开录音设备失败（\(err)）") }
    cleanups.append { AudioDeviceStop(device, p); AudioDeviceDestroyIOProcID(device, p) }
    let started = AudioDeviceStart(device, p)
    guard started == noErr else { finish_fail("开始录音失败（\(started)）") }
    FileHandle.standardError.write("rate \(Int(rate))\n".data(using: .utf8)!)
}

func finish_fail(_ msg: String) -> Never {
    for c in cleanups.reversed() { c() }
    fail(msg)
}

func recordMic(_ which: String) {
    var dev = getDevice(kAudioHardwarePropertyDefaultInputDevice)
    if which != "default" {
        guard let d = allDevices().first(where: { getString($0, kAudioDevicePropertyDeviceUID) == which }) else { fail("找不到这个麦克风：\(which)") }
        dev = d
    }
    if dev == 0 { fail("没有可用的麦克风") }
    run(device: dev, rate: nominalRate(dev))
}

/// 系统录音权限（kTCCServiceAudioCapture）。没决定过时 Process Tap 不弹窗、只送静音，
/// 所以先用 TCC 的私有接口查一下，没决定过就主动请求（AudioCap 等开源工具也是这么做的）。
/// 返回 true 表示允许；接口找不到时返回 true，照常试。
func audioCaptureAllowed() -> Bool {
    guard let h = dlopen("/System/Library/PrivateFrameworks/TCC.framework/Versions/A/TCC", RTLD_NOW),
          let preSym = dlsym(h, "TCCAccessPreflight"), let reqSym = dlsym(h, "TCCAccessRequest") else { return true }
    typealias Pre = @convention(c) (CFString, CFDictionary?) -> Int
    typealias Req = @convention(c) (CFString, CFDictionary?, @escaping @convention(block) (Bool) -> Void) -> Void
    let service = "kTCCServiceAudioCapture" as CFString
    switch unsafeBitCast(preSym, to: Pre.self)(service, nil) {
    case 0: return true   // 已允许
    case 1: return false  // 已拒绝
    default:              // 还没决定：弹系统的授权框，等用户点
        var ok = false
        let sem = DispatchSemaphore(value: 0)
        unsafeBitCast(reqSym, to: Req.self)(service, nil) { granted in ok = granted; sem.signal() }
        _ = sem.wait(timeout: .now() + 120)
        return ok
    }
}

func recordSystem() {
    guard #available(macOS 14.2, *) else { fail("录系统声音要 macOS 14.2 以上") }
    if !audioCaptureAllowed() {
        fail("没有系统录音权限：请在「系统设置 → 隐私与安全性 → 录屏与系统录音」里允许，然后重新开始")
    }
    let desc = CATapDescription(stereoGlobalTapButExcludeProcesses: [])
    desc.uuid = UUID()
    desc.name = "CaptionJury"
    desc.muteBehavior = .unmuted
    desc.isPrivate = true
    var tap = AudioObjectID(kAudioObjectUnknown)
    var err = AudioHardwareCreateProcessTap(desc, &tap)
    guard err == noErr else { fail("创建系统声音监听失败（\(err)），请在「系统设置 → 隐私与安全性 → 录屏与系统录音」里允许") }
    cleanups.append { AudioHardwareDestroyProcessTap(tap) }

    let outDev = getDevice(kAudioHardwarePropertyDefaultOutputDevice)
    guard let outUID = getString(outDev, kAudioDevicePropertyDeviceUID) else { finish_fail("找不到默认输出设备") }
    let aggUID = "CaptionJuryTap-" + UUID().uuidString
    let agg: [String: Any] = [
        kAudioAggregateDeviceNameKey: "CaptionJury 系统声音",
        kAudioAggregateDeviceUIDKey: aggUID,
        kAudioAggregateDeviceMainSubDeviceKey: outUID,
        kAudioAggregateDeviceIsPrivateKey: true,
        kAudioAggregateDeviceIsStackedKey: false,
        kAudioAggregateDeviceTapAutoStartKey: true,
        kAudioAggregateDeviceSubDeviceListKey: [[kAudioSubDeviceUIDKey: outUID]],
        kAudioAggregateDeviceTapListKey: [[kAudioSubTapDriftCompensationKey: true, kAudioSubTapUIDKey: desc.uuid.uuidString]],
    ]
    var aggID = AudioObjectID(kAudioObjectUnknown)
    err = AudioHardwareCreateAggregateDevice(agg as CFDictionary, &aggID)
    guard err == noErr else { finish_fail("创建聚合设备失败（\(err)）") }
    cleanups.append { AudioHardwareDestroyAggregateDevice(aggID) }

    var fmt = AudioStreamBasicDescription()
    var a = addr(kAudioTapPropertyFormat)
    var size = UInt32(MemoryLayout<AudioStreamBasicDescription>.size)
    AudioObjectGetPropertyData(tap, &a, 0, nil, &size, &fmt)
    run(device: aggID, rate: fmt.mSampleRate > 0 ? fmt.mSampleRate : nominalRate(aggID))
}

/// 把自己重新拉起一次，并声明“权限不算在父程序头上”（responsibility_spawnattrs_setdisclaim）。
/// 不这样做的话，麦克风和系统录音权限记在启动它的程序（终端、Claude、Python）名下，
/// 那个程序的 Info.plist 没写录系统声音的用途时，系统不弹窗、直接拒绝。
/// 拉起的子进程继承 stdin / stdout / stderr，数据直接写给 Python；父进程只转发 SIGTERM、等它结束。
func respawnDisclaimed() -> Never? {
    if getenv("AUDIOCAP_CHILD") != nil { return nil }
    typealias Disclaim = @convention(c) (UnsafeMutablePointer<posix_spawnattr_t?>, Int32) -> Int32
    guard let sym = dlsym(UnsafeMutableRawPointer(bitPattern: -2), "responsibility_spawnattrs_setdisclaim"),
          let exe = Bundle.main.executablePath else { return nil }
    var attr: posix_spawnattr_t?
    posix_spawnattr_init(&attr)
    _ = unsafeBitCast(sym, to: Disclaim.self)(&attr, 1)
    setenv("AUDIOCAP_CHILD", "1", 1)
    var argv: [UnsafeMutablePointer<CChar>?] = CommandLine.arguments.map { strdup($0) } + [nil]
    var pid = pid_t(0)
    guard posix_spawn(&pid, exe, nil, &attr, &argv, environ) == 0 else { return nil }
    signal(SIGTERM, SIG_IGN)
    let term = DispatchSource.makeSignalSource(signal: SIGTERM, queue: .main)
    term.setEventHandler { kill(pid, SIGTERM) }
    term.resume()
    DispatchQueue.global().async {
        var status: Int32 = 0
        waitpid(pid, &status, 0)
        exit((status >> 8) & 0xff)
    }
    dispatchMain()
}

let args = CommandLine.arguments
guard args.count >= 2 else { fail("用法：audiocap list | mic <UID|default> | system") }
if args[1] != "list" { respawnDisclaimed() }
switch args[1] {
case "list":
    list()
    exit(0)
case "mic":
    recordMic(args.count > 2 ? args[2] : "default")
case "system":
    recordSystem()
default:
    fail("不认识的命令：\(args[1])")
}

signal(SIGTERM, SIG_IGN)
let term = DispatchSource.makeSignalSource(signal: SIGTERM, queue: .main)
term.setEventHandler { finish() }
term.resume()
// stdin 读到结尾（Python 关掉管道或退出了）就停
DispatchQueue.global().async {
    while FileHandle.standardInput.availableData.count > 0 {}
    DispatchQueue.main.async { finish() }
}
dispatchMain()
