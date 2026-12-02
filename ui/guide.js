/* 「怎么获取密钥？」教程弹层：按地区推荐服务商，每家一步步教注册、拿 API 密钥、粘贴到哪一栏。
   链接和步骤在 2026-12-02 按各家官方页面核实过；官方改版后改这里的 GUIDES。
   外部链接带 data-ext，点了经 Api.open_url 用系统浏览器打开（只放行 https）。 */

/* 用在哪：proof 服务商接口（校对 AI），free 免费大模型，cloud 云端转写，mt 翻译接口（设置 → 翻译） */
const GUIDE_CTX = {
  proof: { title: '校对 AI 用哪家', desc: '校对只发送识别出的文字。一小时视频的校对，一般只要几毛钱。' },
  free: { title: '免费大模型', desc: '不花钱，但模型小：不认识游戏名、店名这类专有名词，适合要求不高、量大的翻译。' },
  cloud: { title: '云端转写用哪家', desc: '音频会上传到服务商，按音频时长收费。不占显卡，和本机模型一起跑。' },
  mt: { title: '翻译接口用哪家', desc: '只发送要翻译的字幕文字，每月有免费额度，一般用不完。翻得快，但不看上下文、不认词库；要人名、术语前后一致，用 AI 翻译。' },
};

/* 每个地区、每种用途推荐哪几家，第一个是首选 */
const GUIDE_PICK = {
  cn: { proof: ['qwen', 'deepseek'], free: ['siliconflow', 'zhipu'], cloud: ['qwen'], mt: ['baidu', 'microsoft'] },
  intl: { proof: ['openai', 'gemini', 'deepseek'], free: ['gemini'], cloud: ['gemini', 'elevenlabs'], mt: ['microsoft', 'baidu'] },
};

const KEEP_KEY = '密钥通常只在创建时完整显示一次，关掉窗口就看不到了。先复制下来存好（比如粘贴到记事本），再回到这里粘贴。';

/* 每家服务商：name 名字，tag 一句话推荐语，price 各用途的价格（大白话），steps 步骤，links 链接 [文字, 网址] */
const GUIDES = {
  qwen: {
    name: '阿里云百炼（通义千问）', region: 'cn',
    tag: '一个密钥两处用：千问系列做校对，qwen3-asr-flash 做云端转写。中国大陆直连。',
    price: {
      proof: 'qwen-flash 约 0.15 元/百万字词输入、1.5 元/百万字词输出，一小时视频校对实测约 1–2 毛钱；qwen-plus 贵几倍，更准。',
      cloud: 'qwen3-asr-flash 约 0.8 元/小时音频（0.00022 元/秒）。',
    },
    note: '新用户实名后，北京地域的模型各有一份免费额度（通常 100 万 token），90 天内有效。',
    steps: [
      { t: '注册阿里云账号并实名认证', d: '没有阿里云账号的先注册（支付宝、淘宝账号可以直接登录）。然后打开实名认证页，个人认证用支付宝扫码或刷脸就行。没实名不发免费额度，也开不了百炼。', links: [['实名认证页', 'https://myaccount.console.aliyun.com/cert-info']] },
      { t: '打开百炼控制台', d: '用刚才的账号登录百炼控制台，第一次登录会自动开通服务，不用另外点开通。', links: [['百炼控制台', 'https://bailian.console.aliyun.com/']] },
      { t: '创建 API Key', d: '打开 API Key 页面，确认地域是「华北2（北京）」（别的地域的密钥本软件用不了）。点「创建 API Key」，弹窗里归属业务空间用默认的，权限选「全部」，点「确定」。', links: [['API Key 页面（北京）', 'https://bailian.console.aliyun.com/cn-beijing/model/settings/api-key']] },
      { t: '马上复制密钥', d: '弹窗里会显示一串 sk- 开头的密钥，点复制。新版密钥只完整显示这一次，关掉后只能看到打了星号的，忘了存只能重新创建。', keep: true },
    ],
    links: [['模型价格', 'https://help.aliyun.com/zh/model-studio/model-pricing'], ['免费额度说明', 'https://help.aliyun.com/zh/model-studio/new-free-quota']],
    model: 'qwen-flash（便宜）或 qwen-plus（更准）',
  },
  deepseek: {
    name: 'DeepSeek', region: 'cn',
    tag: '便宜，中文好，适合日常校对和翻译。只能做校对，不能转写音频。',
    price: { proof: 'deepseek-flash 约 2 元/百万字词输入、8 元/百万字词输出，工作日白天以外半价。本软件用的是不思考的模式（开着思考又慢又贵），一小时视频校对实测约 5–9 毛钱。' },
    note: '先充值才能用，可以只充几块钱试试。',
    steps: [
      { t: '注册 DeepSeek 开放平台', d: '打开开放平台，用手机号或邮箱注册登录。', links: [['DeepSeek 开放平台', 'https://platform.deepseek.com/']] },
      { t: '充值', d: '在开放平台左侧菜单点「充值」，选金额付款。余额用完接口就停，不会自动扣钱。' },
      { t: '创建 API Key', d: '打开 API keys 页面，点「创建 API key」，名字随便填（比如「字幕」），点创建。', links: [['API keys 页面', 'https://platform.deepseek.com/api_keys']] },
      { t: '马上复制密钥', d: '弹窗里的 sk- 开头的一串就是密钥，点复制。', keep: true },
    ],
    links: [['价格', 'https://api-docs.deepseek.com/zh-cn/quick_start/pricing']],
    model: 'deepseek-flash',
  },
  siliconflow: {
    name: '硅基流动', region: 'cn',
    tag: '有免费的小模型，中国大陆直连。实名认证后才能用免费模型。',
    price: { free: '免费模型不花钱；具体哪些免费以价格页标「免费」的为准。' },
    steps: [
      { t: '注册登录', d: '打开硅基流动控制台，点右上角「登录」，用手机号短信或邮箱登录（第一次登录就是注册）。', links: [['硅基流动控制台', 'https://cloud.siliconflow.cn/']] },
      { t: '实名认证', d: '打开个人认证页按提示做（一般用支付宝扫码刷脸）。官方说明：实名认证后才能用全部免费模型。', links: [['实名认证页', 'https://cloud.siliconflow.cn/account/authentication']] },
      { t: '创建 API 密钥', d: '打开 API 密钥页面，点「新建 API 密钥」，描述随便填，确认。', links: [['API 密钥页面', 'https://cloud.siliconflow.cn/account/ak']] },
      { t: '复制密钥', d: '列表里 sk- 开头的一串就是密钥，点复制。', keep: true },
    ],
    links: [['价格（看哪些标了「免费」）', 'https://siliconflow.cn/pricing']],
  },
  zhipu: {
    name: '智谱 GLM', region: 'cn',
    tag: 'GLM-4-Flash 免费，中国大陆直连。',
    price: { free: 'GLM-4-Flash-250414 官方标为免费文本模型。' },
    steps: [
      { t: '注册登录', d: '打开智谱开放平台，点右上角「注册/登录」，用手机号注册。', links: [['智谱开放平台', 'https://open.bigmodel.cn/']] },
      { t: '创建 API Key', d: '打开 API Keys 页面，点添加（新建）API Key，名字随便填。注意要建「模型标准 API」用的密钥：个人套餐、团队套餐的密钥和它互不通用。', links: [['API Keys 页面', 'https://bigmodel.cn/usercenter/proj-mgmt/apikeys']] },
      { t: '复制密钥', d: '在列表里点复制，拿到整串密钥。', keep: true },
    ],
    links: [['价格', 'https://open.bigmodel.cn/pricing']],
  },
  openai: {
    name: 'OpenAI', region: 'intl',
    tag: 'GPT-6 Luna 又便宜又快，实时译文、定稿和纪要实测综合最好。只能做校对和翻译，不能转写音频。中国大陆和香港不能用。',
    price: { proof: 'GPT-6 Luna 约 0.10 美元/百万 token 输入、0.50 美元输出；实时定稿加纪要实测每小时约 6 毛钱人民币，即时译文约 5 毛；一小时视频校对约 4–5 毛钱。' },
    note: '要先在结算页绑卡充值，余额用完请求会失败。',
    steps: [
      { t: '确认所在地区能用', d: 'OpenAI API 只在列表里的国家和地区开放（中国大陆、香港不在列表里，台湾、日本在）。在列表以外使用可能被封号。', links: [['可用地区列表', 'https://developers.openai.com/api/docs/supported-countries']] },
      { t: '注册登录开放平台', d: '打开 OpenAI 开放平台，用邮箱或 Google、微软账号注册登录（和 ChatGPT 是同一个账号，但 API 另外计费，ChatGPT 订阅不包含 API 额度）。', links: [['OpenAI 开放平台', 'https://platform.openai.com/signup']] },
      { t: '绑卡充值', d: '打开结算页，添加付款方式，充一点余额（API 按用量从余额扣）。', links: [['结算页', 'https://platform.openai.com/settings/organization/billing/overview']] },
      { t: '创建 API Key', d: '打开 API keys 页面，点「Create new secret key」，名字随便填，点创建。', links: [['API keys 页面', 'https://platform.openai.com/api-keys']] },
      { t: '马上复制密钥', d: '弹窗里 sk- 开头的一串就是密钥，点复制。关掉弹窗后就看不到完整的了。', keep: true },
    ],
    links: [['价格', 'https://developers.openai.com/api/docs/pricing']],
    model: 'gpt-6-luna',
  },
  gemini: {
    name: 'Google Gemini', region: 'intl',
    tag: '一个密钥两处用：Gemini 做校对，Gemini 3.8 Flash 做云端转写。有免费档。中国大陆和香港不能用。',
    price: {
      proof: 'Gemini 3.8 Flash 约 0.75 美元/百万 token 输入、3.75 美元输出（2027 年 1 月 1 日起翻倍），一小时视频校对约几毛钱人民币；免费档不花钱，但有次数限制。',
      cloud: 'Gemini 3.8 Flash 约 0.9 元/小时音频（2027 年起翻倍）。',
      free: '免费档能用 Gemini 3.8 Flash，有每分钟、每天的次数限制，适合量不大的时候。',
    },
    note: '免费档不用绑卡。要超出免费次数，得绑定结算账号、预付至少 5 美元。',
    steps: [
      { t: '确认所在地区能用', d: 'Gemini API 只在列表里的国家和地区开放（中国大陆、香港不在列表里，台湾在）。', links: [['可用地区列表', 'https://aistudio.google.com/docs/available-regions']] },
      { t: '用 Google 账号登录 AI Studio', d: '打开 Google AI Studio 的 API 密钥页，用 Google 账号登录，按提示同意条款。新用户会自动建好一个项目和一个密钥。', links: [['AI Studio API 密钥页', 'https://aistudio.google.com/apikey']] },
      { t: '创建或复制密钥', d: '列表里已经有密钥的，点它复制；没有就点「Create API key」，选一个项目，确认。', keep: true },
      { t: '（可选）开通付费档', d: '免费档次数不够用时，在 AI Studio 里点「Set up billing」，绑定结算账号并预付（最少 5 美元）。余额用完请求会失败，不会欠费。', links: [['结算说明', 'https://aistudio.google.com/docs/billing']] },
    ],
    links: [['价格', 'https://aistudio.google.com/docs/pricing'], ['免费档次数限制', 'https://aistudio.google.com/rate-limit']],
    model: 'gemini-3.8-flash',
  },
  elevenlabs: {
    name: 'ElevenLabs Scribe v3', region: 'intl',
    tag: '只做云端转写，在我们的几份测试稿上都排前几名。密钥要开 Speech to Text 权限。',
    price: { cloud: 'Scribe v3 0.20 美元/小时音频，带词库再加 0.05 美元，约 1.8 元/小时；免费账号每月有 4.5 小时。' },
    steps: [
      { t: '注册 ElevenLabs', d: '打开注册页，用邮箱或 Google 账号注册。免费账号就能用接口转写。', links: [['注册页', 'https://elevenlabs.io/app/sign-up']] },
      { t: '打开 API Keys 页面', d: '登录后打开 API Keys 设置页（也可以点左下角头像进设置找「API Keys」）。', links: [['API Keys 页面', 'https://elevenlabs.io/app/settings/api-keys']] },
      { t: '创建密钥并开 Speech to Text 权限', d: '点创建 API Key，名字随便填。如果打开了权限限制（Restrict），一定要把「Speech to Text」设成允许访问，其他可以不开；不开这项，转写时会报 401 / 403。' },
      { t: '马上复制密钥', d: '创建后弹出的密钥点复制。', keep: true },
    ],
    links: [['价格', 'https://elevenlabs.io/pricing/api'], ['密钥权限说明', 'https://elevenlabs.io/docs/overview/administration/workspaces/api-keys']],
  },
  microsoft: {
    name: '微软翻译（Azure AI Translator）', region: 'intl',
    tag: '微软官方翻译接口，中日互译质量稳定。要一个 Azure 账号，注册时要绑信用卡验证身份（免费档不扣钱）。',
    price: { mt: '免费档（F0）每月 200 万字符，一小时视频的字幕大约一两万字符；超出要换付费档（S1），约 10 美元/百万字符。' },
    steps: [
      { t: '注册 Azure 账号', d: '打开 Azure 免费账户页，用微软账号登录并按提示注册。要填手机号和信用卡做身份验证，选免费档不会扣钱。', links: [['Azure 免费账户', 'https://azure.microsoft.com/free/']] },
      { t: '创建「翻译」资源', d: '登录 Azure 门户，点下面的链接直接打开创建页（或在顶部搜索「Translator」）。订阅选你的订阅；资源组没有就点「新建」随便起个名；区域选离你近的（如 East Asia）；名称随便填；定价层选「Free F0」。点「查看 + 创建」→「创建」，等一两分钟部署完成。', links: [['创建翻译资源', 'https://portal.azure.com/#create/Microsoft.CognitiveServicesTextTranslation']] },
      { t: '复制密钥和区域', d: '部署完点「转到资源」，左侧选「密钥和终结点」（Keys and Endpoint）。复制「密钥 1」，再记下「位置/区域」那一栏（如 eastasia）。两个都要填。' },
    ],
    links: [['价格', 'https://azure.microsoft.com/pricing/details/cognitive-services/translator/'], ['官方创建教程', 'https://learn.microsoft.com/azure/ai-services/translator/create-translator-resource']],
  },
  baidu: {
    name: '百度翻译开放平台', region: 'cn',
    tag: '中国大陆直连、注册简单，用手机号和实名认证就行，不用信用卡。',
    price: { mt: '通用文本翻译每月有免费字符额度，个人认证后额度更高，一般个人用不完；超出按字符计费。具体额度以官网为准。' },
    steps: [
      { t: '登录百度翻译开放平台', d: '用百度账号登录（没有就用手机号注册一个），首次进入按提示「成为开发者」，填写基本信息。', links: [['百度翻译开放平台', 'https://fanyi-api.baidu.com/']] },
      { t: '完成个人认证', d: '在管理控制台按提示做个人实名认证（填身份证信息），通过后免费额度更高。不认证也能用，只是额度少。' },
      { t: '开通「通用文本翻译」', d: '在产品服务里找到「通用文本翻译」，点「开通」，选标准版或高级版（个人认证后可以选高级版）。', links: [['通用文本翻译', 'https://fanyi-api.baidu.com/product/11']] },
      { t: '复制 APP ID 和密钥', d: '打开「管理控制台 → 开发者信息」，复制 APP ID（一串数字）和密钥。注意：「API Key 管理」页的 Key 用不上，要的是开发者信息页这两个。', links: [['开发者信息页', 'https://fanyi-api.baidu.com/manage/developer']] },
    ],
    links: [['百度翻译开放平台', 'https://fanyi-api.baidu.com/']],
  },
};

/* 最后一步「回到软件粘贴」：按入口说粘贴到哪一栏 */
function guidePaste(id, ctx) {
  const g = GUIDES[id];
  const both = g.price.proof && g.price.cloud;
  if (id === 'microsoft') return '设置 → 翻译 → 「微软翻译」一栏：左边粘贴密钥，右边填区域（如 eastasia），点「保存」。之后翻译方式就能选「微软翻译」。';
  if (id === 'baidu') return '设置 → 翻译 → 「百度翻译」一栏：左边填 APP ID，右边粘贴密钥，点「保存」。之后翻译方式就能选「百度翻译」。';
  if (ctx === 'free' && ['siliconflow', 'zhipu'].includes(id)) return `设置 → API 接口 → 「免费大模型」，在 ${esc(g.name)} 那一行的密钥框里粘贴，点「保存」。`;
  if (ctx === 'cloud') {
    return '设置 → API 接口 → 「云端转写」，在这家的卡片里粘贴密钥，点「保存」，再勾上「用于中文」「用于日语」。开启多模型对照时就会一起识别。'
      + (both ? `这个密钥和同一页 ${esc(g.name)} 的服务商接口共用，填一处两边都能用。` : '');
  }
  return `设置 → API 接口 → 点「＋ 添加接口」，服务商选「${esc(g.name.replace('ElevenLabs Scribe v3', 'ElevenLabs'))}」，在「API 密钥」一栏粘贴，点「保存」，再点「获取模型列表」选模型${g.model ? `（推荐 ${esc(g.model)}）` : ''}。`
    + (both ? '同一个密钥也能用于云端转写。' : '');
}

/* 默认地区：系统时区是中国大陆的选「中国大陆」，否则选「中国大陆以外」；用户切换过就记住 */
function guideRegion() {
  if (S.gRegion) return S.gRegion;
  let tz = '';
  try { tz = Intl.DateTimeFormat().resolvedOptions().timeZone || ''; } catch (e) { /* 拿不到时区就按中国大陆 */ }
  return /^Asia\/(Shanghai|Chongqing|Harbin|Urumqi|Kashgar)$/.test(tz) || !tz ? 'cn' : 'intl';
}

const extLink = ([label, url]) => `<a class="gd-link" href="${esc(url)}" data-ext title="${esc(url)}">${esc(label)}<svg viewBox="0 0 16 16" aria-hidden="true"><path d="M9 3h4v4M13 3 7.5 8.5M11 9.5V13H3V5h3.5"/></svg></a>`;

/* 打开教程：ctx 是用途，id 直接打开某家的教程（不传就先看推荐） */
function guide(ctx, id) {
  ctx = GUIDE_CTX[ctx] ? ctx : 'proof';
  const opener = document.activeElement;
  let box = $('#guide');
  if (!box) {
    box = document.createElement('div');
    box.id = 'guide';
    box.className = 'gd-back';
    $('.app').appendChild(box);
  }
  const close = () => {
    box.remove();
    document.removeEventListener('keydown', onKey, true);
    if (opener && opener.focus && document.contains(opener)) opener.focus();
  };
  const onKey = (e) => {
    if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); close(); }
    else if (e.key === 'Tab') {  // 焦点只在弹层里转
      const f = [...box.querySelectorAll('button,a[href],select,input')].filter((x) => x.offsetParent);
      if (!f.length) return;
      const i = f.indexOf(document.activeElement);
      if (e.shiftKey && i <= 0) { e.preventDefault(); f[f.length - 1].focus(); }
      else if (!e.shiftKey && i === f.length - 1) { e.preventDefault(); f[0].focus(); }
    }
  };
  document.addEventListener('keydown', onKey, true);

  const draw = (cur) => {
    const head = (title, back) => `<header class="gd-head">${back ? `<button class="btn sm ghost" type="button" data-gback aria-label="返回推荐">← 返回</button>` : ''}<h2 id="gd-title">${title}</h2><button class="btn sm ghost gd-x" type="button" data-gclose aria-label="关闭">关闭</button></header>`;
    let body;
    if (!cur) {
      const reg = guideRegion();
      const pick = GUIDE_PICK[reg][ctx];
      const rest = Object.keys(GUIDES).filter((k) => !pick.includes(k) && GUIDES[k].price[ctx]);
      const card = (k, i) => {
        const g = GUIDES[k];
        return `<button class="gd-card${i === 0 ? ' top' : ''}" type="button" data-gopen="${k}"><span class="gd-name"><b>${esc(g.name)}</b>${i === 0 ? '<span class="chip">首选</span>' : ''}</span><span>${esc(g.tag)}</span><span class="gd-price">${esc(g.price[ctx] || '')}</span><span class="gd-go">看怎么获取密钥 →</span></button>`;
      };
      body = `${head(GUIDE_CTX[ctx].title)}
        <div class="gd-body">
          <p class="desc">${GUIDE_CTX[ctx].desc}</p>
          <div class="seg gd-reg" role="group" aria-label="你在哪里"><button type="button" data-greg="cn" class="${reg === 'cn' ? 'on' : ''}" aria-pressed="${reg === 'cn'}">我在中国大陆</button><button type="button" data-greg="intl" class="${reg === 'intl' ? 'on' : ''}" aria-pressed="${reg === 'intl'}">我在中国大陆以外</button></div>
          <div class="gd-cards">${pick.map(card).join('')}</div>
          ${rest.length ? `<p class="faint small">其他地区推荐的：${rest.map((k) => `<button class="gd-inline" type="button" data-gopen="${k}">${esc(GUIDES[k].name)}</button>`).join('、')}</p>` : ''}
          ${ctx === 'proof' ? '<p class="faint small">设置里还能选 Kimi、OpenRouter、Claude 等，做法都一样：到官网控制台找「API Keys」创建密钥，复制后在「添加接口」里粘贴。没有 API 密钥、只订阅了 Claude、ChatGPT 这类网页版，可以把校对方式改成「复制给 Agent」。</p>' : ''}
        </div>`;
    } else {
      const g = GUIDES[cur];
      const steps = g.steps.map((s) => `<li><b>${esc(s.t)}</b><p>${esc(s.d)}</p>${s.keep ? `<p class="warn">${KEEP_KEY}</p>` : ''}${(s.links || []).length ? `<div class="gd-links">${s.links.map(extLink).join('')}</div>` : ''}</li>`).join('')
        + `<li><b>回到本软件粘贴</b><p>${guidePaste(cur, ctx)}</p><p class="faint small">密钥用 Windows DPAPI 加密保存在本机，只有当前 Windows 账户能解开。不要把密钥发给别人或贴到网上。</p></li>`;
      const price = ['proof', 'cloud', 'free', 'mt'].filter((k) => g.price[k]).map((k) => `<li>${{ proof: '校对', cloud: '云端转写', free: '免费', mt: '翻译' }[k]}：${esc(g.price[k])}</li>`).join('');
      body = `${head(`怎么获取 ${esc(g.name)} 的密钥`, true)}
        <div class="gd-body">
          <p>${esc(g.tag)}</p>
          <ul class="gd-price-list">${price}${g.note ? `<li>${esc(g.note)}</li>` : ''}</ul>
          <ol class="gd-steps">${steps}</ol>
          <div class="gd-links">${g.links.map(extLink).join('')}</div>
          <p class="faint small">价格和页面按 2026 年 12 月的官方页面整理，服务商可能会调整，以官网为准。链接会用系统浏览器打开。</p>
        </div>`;
    }
    box.innerHTML = `<div class="gd" role="dialog" aria-modal="true" aria-labelledby="gd-title">${body}</div>`;
    box.querySelector('[data-gclose]').onclick = close;
    const back = box.querySelector('[data-gback]');
    if (back) back.onclick = () => draw(null);
    box.querySelectorAll('[data-gopen]').forEach((b) => { b.onclick = () => draw(b.dataset.gopen); });
    box.querySelectorAll('[data-greg]').forEach((b) => { b.onclick = () => { S.gRegion = b.dataset.greg; draw(null); box.querySelector(`[data-greg="${b.dataset.greg}"]`).focus(); }; });
    box.querySelector('.gd-body').scrollTop = 0;
    (box.querySelector('[data-gback]') || box.querySelector('[data-gclose]')).focus();
  };
  box.onclick = (e) => { if (e.target === box) close(); };  // 点弹层外面关掉
  draw(GUIDES[id] ? id : null);
}

/* 全局：带 data-ext 的链接用系统浏览器打开，不在程序窗口里跳走 */
document.addEventListener('click', async (e) => {
  const a = e.target.closest && e.target.closest('a[data-ext]');
  if (!a) return;
  e.preventDefault();
  const r = await api().open_url(a.getAttribute('href'));
  if (r && r.error) toast(r.error);
});

/* 页面里任何带 data-guide="用途[:服务商]" 的按钮都打开教程 */
document.addEventListener('click', (e) => {
  const b = e.target.closest && e.target.closest('[data-guide]');
  if (!b) return;
  e.preventDefault();
  const [ctx, id] = b.dataset.guide.split(':');
  guide(ctx, id);
});

/* 现在校对用的接口是哪家服务商（新建页缺密钥的提示链到这家的教程；不是接口方式时返回空） */
function proofProv() {
  const c = S.cfg || {};
  const m = /^api:(.+)$/.exec(c.proof_engine || '');
  const a = m && (c.apis || []).find((x) => String(x.id) === m[1]);
  return (a && a.provider) || c.proof_provider || '';
}
