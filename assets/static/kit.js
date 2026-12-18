// DOM primitives keep server and user content as text, including filenames and error messages.
export function el(selector, attrs = {}, ...children) {
  const [tag, ...classes] = selector.split('.')
  const node = document.createElement(tag)
  node.className = classes.join(' ')
  for (const [key, value] of Object.entries(attrs)) {
    if (value == null || value === false) continue
    if (typeof value === 'function') node.addEventListener(key, value)
    else if (key === 'value') node.value = value
    else node.setAttribute(key, value === true ? '' : value)
  }
  for (let child of children.flat(Infinity)) {
    if (child === undefined || child === null || child === false) continue
    if (typeof child === 'object' && !(child instanceof Node)) child = JSON.stringify(child)
    node.append(child)
  }
  return node
}
export const box = (classes, ...kids) => el(classes ? 'div.' + classes : 'div', {}, kids)
export const stack = (...kids) => box('stack', kids)
export const row = (...kids) => box('row', kids)
export const grid = (...kids) => box('grid', kids)
export const section = (title, ...kids) => box('panel.stack', el('h3', {}, title), kids)
export const heading = (title, ...actions) => box('between', el('h2', {}, title), row(actions))
export const p = (text) => el('p.hint', {}, text)
export const empty = (text) => box('empty', text)
export const bold = (text) => el('strong', {}, text)
export const code = (text) => el('code', {}, text)
export const loading = () => box('empty', el('span.spinner'), ' 正在加载…')
export const more = (title, ...kids) => el('details', {}, el('summary', {}, title), stack(kids))
export const json = (object, title = '查看详情') =>
  more(title, el('pre', {}, JSON.stringify(object, null, 2)))
export const array = (text) =>
  text
    .split(/[，、,\n]/)
    .map((t) => t.trim())
    .filter(Boolean)
export const compact = (obj) =>
  Object.fromEntries(Object.entries(obj).filter(([, v]) => v != null && v !== ''))
export const list = (data) => (Array.isArray(data) ? data : data?.items || [])
export const short = (id) => (id || '—').slice(0, 12)
export function time(value) {
  if (!value) return '—'
  const d = new Date(value)
  if (Number.isNaN(+d)) return String(value)
  return d.toLocaleString('zh-CN', { dateStyle: 'medium', timeStyle: 'short' })
}
export function parse(input, type = 'object') {
  let result
  try {
    result = JSON.parse(input.value || (type === 'array' ? '[]' : '{}'))
  } catch (error) {
    throw new Error('请检查 JSON 格式。' + error.message)
  }
  if (!result || typeof result !== 'object' || (type === 'array') !== Array.isArray(result)) {
    throw new Error(type === 'array' ? '此处需要 JSON 数组。' : '此处需要 JSON 对象。')
  }
  return result
}
export function input(value = '', placeholder = '', options = {}) {
  return el('input', { type: 'text', value, placeholder, ...options })
}
export const area = (value = '', placeholder = '', rows = 3) =>
  el('textarea', { value, rows, placeholder })
export const raw = (value, rows) =>
  el('textarea.raw', { value: JSON.stringify(value, null, 2), rows: rows || 4, spellcheck: 'false' })
export const check = (checked = false) => el('input', { type: 'checkbox', checked })
export function label(title, child, help) {
  if (typeof title === 'string') child.setAttribute('aria-label', title)
  return el('label.field', {}, title, child, help && p(help))
}
export const tick = (child, title) => el('label.tick', {}, child, title)
export function select(dict, value) {
  const options = Array.isArray(dict) ? dict.map((v) => [v, v]) : Object.entries(dict)
  return el(
    'select',
    {},
    options.map(([k, v]) => el('option', { selected: k === value, value: k }, v)),
  )
}
export function required(node, title) {
  const value = node.value.trim()
  if (!value || !node.reportValidity()) {
    node.focus()
    throw new Error('请填写有效的' + title)
  }
  return value
}
export function form(onSubmit, title, ...fields) {
  const submit = el('button.primary', { type: 'submit' }, title)
  return el(
    'form.stack',
    {
      submit(e) {
        e.preventDefault()
        run(submit, onSubmit)
      },
    },
    fields,
    row(submit),
  )
}

const paths = {
  supplements: 'M5 3h14v18H5ZM9 8h6M12 12v6M9 15h6',
  alerts: 'M4 18h16l-2-3V9a6 6 0 1 0-12 0v6ZM10 21h4M12 3V2',
  home: 'M3 9l9-6 9 6v12H3ZM9 21v-8h6v8',
  library: 'M3 5h7l2 3h9v12H3ZM3 11h18',
  add: 'M12 4v16M4 12h16',
  upload: 'M5 15v5h14v-5M6 9l6-6 6 6M12 4v12',
  next: 'M5 12h14m-6-6 6 6-6 6',
  media: 'M3 4h18v16H3ZM3 18l6-6 3 3 4-5 5 6M8 8h1',
  search: 'M17 10a7 7 0 1 1-14 0 7 7 0 0 1 14 0ZM15 15l6 6',
  studio: 'M4 19l12-12 2 2L6 21ZM8 4v5M5.5 6.5h5M18 14v6m-3-3h6M16 2h.2',
  jobs: 'M8 4h13M8 12h13M8 20h13M3 4h.1M3 12h.1M3 20h.1',
  review: 'M6 3h12v18H6ZM9 11l2 2 4-5M9 17h6',
  grants: 'M12 2l8 4v6q0 5-8 10-8-5-8-10V6ZM8 12l3 3 5-6',
  supply: 'M3 7l9-5 9 5v10l-9 5-9-5ZM3 7l9 5 9-5m-9 5v10M8 5l8 4',
  admin:
    'M3 7h5m4 0h9M3 17h11m4 0h3M12 7a2 2 0 1 1-4 0 2 2 0 0 1 4 0ZM18 17a2 2 0 1 1-4 0 2 2 0 0 1 4 0Z',
  events: 'M3 12a9 9 0 1 0 2-6L3 8M3 3v5h5m4-1v6l4 2',
  evaluation: 'M3 3v18h18M8 15V9m5 6V4m5 11v-4',
  logout: 'M10 3H4v18h6m-1-9h12m-5-5 5 5-5 5',
  close: 'M5 5l14 14M5 19 19 5',
  menu: 'M3 5h18M3 12h18M3 19h18',
  refresh: 'M20 10a8 8 0 1 0 0 5M20 4v6h-6',
  copy: 'M9 9h12v12H9ZM15 6V3H3v12h3',
  character: 'M17 8a5 5 0 1 1-10 0 5 5 0 0 1 10 0ZM3 21c2-8 16-8 18 0',
  product: 'M4 8h16l1 13H3ZM8 10V6a4 4 0 0 1 8 0v4',
  scene: 'M2 20l8-14 5 9 3-5 5 10ZM19 5a2 2 0 1 1-4 0 2 2 0 0 1 4 0',
  collection: 'M3 3h7v7H3ZM14 3h7v7h-7ZM3 14h7v7H3ZM14 14h7v7h-7Z',
}
export function icon(name) {
  const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg')
  const path = document.createElementNS(svg.namespaceURI, 'path')
  svg.setAttribute('viewBox', '0 0 24 24')
  svg.setAttribute('aria-hidden', 'true')
  path.setAttribute('d', paths[name] || paths.media)
  svg.append(path)
  return svg
}

export const kinds = {
  character: '人物角色',
  product: '商品与服务',
  scene: '场景空间',
  collection: '资产套组',
}
export const roles = {
  admin: '管理员',
  editor: '制作人',
  reviewer: '复核人',
  rights: '访问管理',
  consumer: '接入应用',
  partner: '合作伙伴',
}
export const origins = {
  photo: '实拍',
  recording: '录制',
  illustration: '插画 / 示意',
  document: '资料',
  generated: '生成',
  derived: '派生',
  composite: '合成',
  web: '联网导入',
}
export const states = {
  draft: '草稿',
  returned: '退回',
  verified: '已核验',
  published: '已发布',
  disabled: '已停用',
  pending: '待处理',
  queued: '排队中',
  running: '制作中',
  partial: '部分可用',
  failed: '失败',
  completed: '已完成',
  unknown: '结果未知',
  blocked: '已阻断',
  cancelled: '已取消',
  ready: '可用',
  approved: '已通过',
  denied: '已拒绝',
  active: '生效中',
  revoked: '已撤销',
  expired: '已到期',
}
export function badge(state) {
  const good = ['published', 'verified', 'completed', 'ready', 'approved', 'active']
  const bad = ['failed', 'blocked', 'returned', 'unknown', 'denied', 'revoked', 'expired']
  return el(
    'span.badge.' + (good.includes(state) ? 'ok' : bad.includes(state) ? 'warn' : 'neutral'),
    {},
    states[state] || state,
  )
}
export function gaps(items) {
  if (!items?.length) return null
  return box(
    'gaps',
    items.map((g) =>
      row(
        bold(human(g.key || '')),
        g.message || human(g.code) || g,
        g.nextActions?.map(human).join(' / '),
      ),
    ),
  )
}

const app = document.querySelector('#app')
export { app }
export let me = null
let token = ''
let session = 0
const unresolved = new Map()
export let navigate
export function setup(router) {
  navigate = router
}
export const can = (...allowed) => me?.role === 'admin' || allowed.includes(me?.role)
export function purposes() {
  const options = me.purposes.filter((v) => v !== '*')
  return options.length && !me.purposes.includes('*')
    ? options
    : ['preview', 'edit.reference', 'catalog.internal-preview']
}
export const purpose = () => select(purposes())
export const id = (value) => {
  if (!value || /^[.]+$/.test(String(value))) throw new Error('缺少有效编号')
  return encodeURIComponent(value)
}
export const unique = () => crypto.randomUUID()
export async function digest(bytes) {
  const data = typeof bytes === 'string' ? new TextEncoder().encode(bytes) : bytes
  const hash = await crypto.subtle.digest('SHA-256', data)
  return Array.from(new Uint8Array(hash), (n) => n.toString(16).padStart(2, '0')).join('')
}
export async function login(secret) {
  if (!isSecureContext) throw new Error('请通过 HTTPS 或本机地址访问工作台')
  const profile = await api('me', { secret })
  token = secret
  me = profile
  session++
}
export function logout() {
  me = null
  token = ''
  unresolved.clear()
  session++
  document.querySelectorAll('dialog').forEach((n) => n.close())
  document.querySelector('#notices').replaceChildren()
  navigate('login')
}
export async function api(path, { payload, etag, secret, file, key } = {}) {
  const current = session
  const url = new URL('/v1/' + path, location.origin)
  if (url.origin !== location.origin || !url.pathname.startsWith('/v1/'))
    throw new Error('无效的取件地址')
  const headers = { Authorization: 'Bearer ' + (secret || token) }
  const method = etag ? 'PATCH' : payload === undefined ? 'GET' : 'POST'
  const body = JSON.stringify(payload)
  let fingerprint
  if (body) {
    headers['Content-Type'] = 'application/json'
    fingerprint = await digest([method, path, etag, body].join('\n'))
    headers['Idempotency-Key'] = unresolved.get(fingerprint) || key || unique()
    if (etag) headers['If-Match'] = etag
  }
  if (current !== session) throw new Error('会话已切换')
  let response
  let data
  try {
    response = await fetch(url, {
      method,
      headers,
      body,
      credentials: 'omit',
      cache: 'no-store',
      redirect: 'error',
      signal: AbortSignal.timeout(
        file || payload?.localExperts || body?.length > 50000 ? 120000 : 45000,
      ),
    })
    data = file && response.ok ? await response.blob() : await response.json()
  } catch (error) {
    if (body && current === session) unresolved.set(fingerprint, headers['Idempotency-Key'])
    throw new Error(
      '连接中断或响应异常。' +
        (body ? '提交结果待核。请先查询记录，相同请求将沿用原键。' : '请检查网络后重试。'),
      { cause: error },
    )
  }
  if (current !== session) throw new Error('会话已切换')
  if (fingerprint) {
    if (response.status >= 500) unresolved.set(fingerprint, headers['Idempotency-Key'])
    else unresolved.delete(fingerprint)
  }
  if (!response.ok) {
    const detail = data.issues?.length ? ' ' + JSON.stringify(data.issues).slice(0, 360) : ''
    if (response.status === 401 && me && !secret) logout()
    throw new Error(
      (data.message || data.code || data.detail || '请求失败 ' + response.status) +
        detail +
        (response.status === 412 ? ' 草稿已变化，请重新打开并核对。' : ''),
    )
  }
  return data
}
export const post = (path, payload, opts) => api(path, { payload, ...opts })
export function notify(text, warn = false) {
  const holder =
    document.querySelector('dialog[open]:last-of-type') || document.querySelector('#notices')
  const message = box(
    warn ? 'toast.error' : 'toast',
    text,
    btn('关闭提示', () => message.remove(), 'icon', 'close'),
  )
  ;(holder.querySelector('.dialog-alert') || holder).append(message)
  setTimeout(() => message.remove(), warn ? 16000 : 4200)
}
export function report(error) {
  notify(error.message || '操作未完成', true)
}
export async function run(button, action) {
  if (button.disabled) return
  button.disabled = true
  button.setAttribute('aria-busy', 'true')
  try {
    await action()
  } catch (error) {
    report(error)
  } finally {
    button.removeAttribute('aria-busy')
    button.disabled = false
  }
}
export function btn(text, action, theme = '', glyph) {
  const button = el(
    'button' + (theme ? '.' + theme : ''),
    {
      type: 'button',
      title: theme === 'icon' ? text : null,
      'aria-label': text,
      click() {
        run(button, action)
      },
    },
    glyph && icon(glyph),
    theme !== 'icon' && text,
  )
  return button
}
export const primary = (text, action, glyph) => btn(text, action, 'primary', glyph)
export function copy(text, description = short(text)) {
  return btn(
    description,
    async () => {
      await navigator.clipboard.writeText(text)
      notify('已复制编号')
    },
    'copy',
    'copy',
  )
}
export function modal(title, content, wide = false) {
  const dialog = el(
    wide ? 'dialog.wide' : 'dialog',
    { 'aria-label': title },
    box(
      'between.cap',
      el('h2', {}, title),
      btn('关闭', () => dialog.close(), 'icon', 'close'),
    ),
    box('dialog-alert', []),
    box('body', content),
  )
  dialog.addEventListener('close', () => dialog.remove(), { once: true })
  document.body.append(dialog)
  dialog.showModal()
  return dialog
}
export function reason(title, action, description = '提交后，系统会记录本次决定和操作人。') {
  const note = area('', '请说明原因')
  const dialog = modal(
    title,
    stack(
      p(description),
      label('操作依据', note),
      btn(
        title,
        async () => {
          await action(required(note, '操作依据'))
          dialog.close()
        },
        'danger',
      ),
    ),
  )
}
export function tabs(pages, initial, update) {
  const bar = box('tabs')
  const content = stack()
  let active
  for (const [key, title] of Object.entries(pages)) {
    const tab = btn(
      title,
      async () => {
        active = key
        for (const child of bar.children) child.setAttribute('aria-pressed', String(child === tab))
        content.replaceChildren(loading())
        try {
          const panel = await update(key)
          if (key === active) content.replaceChildren(panel)
        } catch (error) {
          if (key === active)
            content.replaceChildren(
              empty(error.message),
              btn('重试', () => tab.click()),
            )
        }
      },
      'tab',
    )
    bar.append(tab)
    if (key === initial) tab.click()
  }
  return stack(bar, content)
}
// Each pagination state belongs only to its own panel and query.
export function paged(path, render, limit = 24) {
  const container = stack()
  const prev = btn('上一页', () => load(history.pop()))
  const next = btn('下一页', () => {
    history.push(cursor)
    return load(after)
  })
  const history = []
  let cursor = 0,
    after
  async function load(start) {
    cursor = start
    container.replaceChildren(loading())
    try {
      const data = await api(
        path + (path.includes('?') ? '&' : '?') + new URLSearchParams({ limit, cursor }),
      )
      after = data.nextCursor === cursor ? null : data.nextCursor
      const page = render(list(data))
      const buttons = row(history.length ? prev : null, after != null ? next : null)
      container.replaceChildren(page, buttons)
    } catch (error) {
      container.replaceChildren(
        empty(error.message),
        btn('重试', () => load(start)),
      )
    }
  }
  load(0)
  return container
}

const labels = {
  energy: '能源',
  materials: '材料',
  supports: '支点',
  clearance: '净空',
  cropCalendar: '农事日历',
  replica: '仿建标记',
  region: '地域',
  month: '月份',
  crop: '作物',
  farmStage: '农事阶段',
  lookout: '观景点',
  waterLevel: '水位',
  buildingPhase: '建筑阶段',
  community: '社群',
  period: '年代',
  occasion: '场合',
  tool: '器具',
  action: '行为',
  skuId: 'SKU',
  spaceId: '空间',
  stateId: '状态',
  cameraId: '机位',
  capacity: '容量',
  material: '材质',
  lookId: '造型',
  outfit: '衣着',
  expression: '表情',
  pose: '姿态',
  front: '正面',
  side: '侧面',
  back: '背面',
  label: '标签',
  reverse: '反打',
  process: '过程',
  arrival: '到店',
  result: '结果',
  'three-quarter': '斜侧',
  left: '左侧',
  truth: '资料性质',
  packId: '包装版',
  members: '成员',
  general: '常规',
  fabric: '面料',
  plate: '铭牌',
  ports: '接口',
  ingredients: '配料',
  nutrition: '营养',
  capturedAt: '拍摄时间',
  location: '地点',
  direction: '朝向',
  MISSING_VIEW: '缺少视图',
  EXPIRED: '已过期',
  MISSING_EVIDENCE: '缺少依据',
  CONFLICT: '存在冲突',
  UNVERIFIED: '尚未核实',
  EMPTY_COLLECTION: '套组为空',
  VARIANT_CONFLICT: '版本不匹配',
  LANDMARK_EVIDENCE: '缺少地标证据',
  CREATIVE_ONLY: '仅供创意用途',
  CURRENT_PACK_PHOTO_MISSING: '缺少当期包装原图',
  MISSING_LAYERS: '缺少图层',
  INPUT_COUNT: '输入数量不符',
  MODEL_NOT_CONFIGURED: '模型未配置',
  'add-media': '请补充素材',
  'configure-local': '请配置本地模型',
  'place-layers': '请设置图层位置',
  NO_MATCH: '未匹配',
  UNAVAILABLE: '不可用',
  INPUT_COMBINATION_UNSUPPORTED: '接收端不支持此组合',
  MEDIA_UNAVAILABLE: '素材不可用',
  FIELD_UNAVAILABLE: '事实不可用',
  VARIANT_MISMATCH: '版本不匹配',
  SUPPLEMENT_REQUIRED: '需要补件',
  'request-evidence': '请补充依据',
  'request-shoot': '需补拍',
  'request-access': '检查应用访问范围',
  'request-supplement': '可申请补件',
  produce: '可制作',
  'change-channel': '请核对渠道',
}
export const human = (key) => (Object.hasOwn(labels, key) ? labels[key] : key)
