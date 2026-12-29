"""实时录音的 16 位 PCM 转换。Python 3.13 起由 audioop-lts 提供同名模块。"""
import audioop


def converter(channels, rate, target_rate):
    """给每个音源单独建一个转换器，跨回调保留重采样状态。"""
    state = None

    def convert(data):
        nonlocal state
        if channels == 2:
            data = audioop.tomono(data, 2, 0.5, 0.5)
        if rate != target_rate:
            data, state = audioop.ratecv(data, 2, 1, rate, target_rate, state)
        return data

    return convert


def mix(parts):
    """按音源顺序逐次相加，每次都限制在 16 位有符号整数范围内。"""
    out = parts[0]
    for part in parts[1:]:
        out = audioop.add(out, part, 2)
    return out
