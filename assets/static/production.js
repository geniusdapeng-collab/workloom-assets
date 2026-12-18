import {
  api,
  area,
  array,
  badge,
  bold,
  box,
  btn,
  can,
  check,
  code,
  compact,
  copy,
  el,
  empty,
  gaps,
  grid,
  heading,
  human,
  id,
  input,
  json,
  label,
  modal,
  more,
  navigate,
  notify,
  p,
  paged,
  parse,
  post,
  primary,
  purpose,
  raw,
  reason,
  required,
  row,
  section,
  select,
  short,
  stack,
  tick,
  time,
} from './kit.js'
import { chooseMedia, mediaCard, ownership, preview, regionPicker, thumb, upload } from './media.js'
import { chooseAsset } from './catalog.js'

const themeNames = {
  'sci-fi': '科幻',
  rural: '乡村田园',
  mountain: '风景名胜',
  city: '城市地标',
  festival: '地域风土人情',
}
const options = {
  theme: themeNames,
  model: { station: '场站', kettle: '手冲壶', character: '角色' },
  views: {
    front: '正面',
    'three-quarter': '斜侧',
    side: '右侧',
    left: '左侧',
    back: '背面',
    reverse: '反打',
  },
  expressions: { smile: '微笑', neutral: '平静', surprise: '惊讶', focus: '专注' },
  poses: { stand: '站立', wave: '挥手', present: '展示', reach: '前伸', walk: '行走' },
  times: { day: '日景', night: '夜景' },
  season: { spring: '春', summer: '夏', autumn: '秋', winter: '冬' },
  source: { commons: 'Wikimedia Commons', nasa: 'NASA', openverse: 'Openverse' },
  mode: { crop: '裁切', detail: '细节', annotate: '标注', scale: '比例', cutout: '去底', white: '白底' },
}
options.expression = options.expressions
const names = {
  theme: '设计主题',
  season: '季节',
  seed: '随机种子',
  views: '机位',
  times: '时段',
  expressions: '表情',
  transparent: '透明底',
  poses: '动作',
  model: '模型',
  frames: '帧数',
  outfit: '配色',
  mode: '加工方式',
  protect: '保护区域列表',
  box: '左、上、宽、高',
  layers: '前景图层参数',
  markers: '跟踪点列表',
  fps: '每秒帧数',
  requiredViews: '必需视角',
  width: '宽度',
  height: '高度',
  leftArm: '左臂角度',
  rightArm: '右臂角度',
  mouth: '张口幅度',
  yaw: '水平转角',
  expression: '表情',
  gainDb: '增益 dB',
  fadeMs: '淡入淡出 ms',
  lowDb: '低频 dB',
  highDb: '高频 dB',
  thresholdDb: '压缩阈值 dB',
  ratio: '压缩比',
  count: '取帧数量',
  prompt: '提示词',
  source: '检索来源',
  query: '公开查询词',
  limit: '候选数',
  publicQuery: '允许将此查询词发送给选定来源',
}
const ranges = { leftArm: [0, 165, 1], rightArm: [0, 165, 1], mouth: [0, 1, 0.01], yaw: [-180, 180, 1] }
const external = {
  title: '联网找图',
  description: '仅发出公开查询词。外部来源返回线索后，按需选择导入。',
  example: { source: 'commons', query: '', limit: 5, publicQuery: false },
  minInputs: 0,
  maxInputs: 0,
}
function control(op, k, v) {
  const title = names[k] || k
  if (ranges[k]) {
    const [min, max, step] = ranges[k]
    const node = input(v, '', { type: 'range', min, max, step })
    const meter = el('output', {}, v)
    node.oninput = () => {
      meter.value = node.value
    }
    return { view: label(row(title, meter), node), get: () => node.valueAsNumber }
  }
  if (typeof v === 'boolean') {
    const node = check(v)
    return { view: tick(node, title), get: () => node.checked }
  }
  if (Array.isArray(v) && options[k] && op !== 'inspect') {
    const pairs = Object.entries(options[k])
      .filter(([key]) => key !== (op === 'scene' ? 'back' : 'reverse'))
      .map(([key, text]) => ({ key, text, node: check(v.includes(key)) }))
    return {
      view: stack(bold(title), row(pairs.map((x) => tick(x.node, x.text)))),
      get: () => {
        const selected = pairs.filter((x) => x.node.checked).map((x) => x.key)
        if (!selected.length) throw new Error('请至少选择一个' + title)
        return selected
      },
    }
  }
  if (typeof v === 'object') {
    const node = raw(v, Math.min(7, v.length * 2 + 1))
    return {
      view: label(title, node),
      get: () => parse(node, 'array'),
      set: (val) => {
        node.value = JSON.stringify(val)
      },
    }
  }
  const node = options[k]
    ? select(options[k], v)
    : typeof v === 'number'
      ? input(v, '', { type: 'number', step: 'any' })
      : k === 'prompt'
        ? area(v)
        : input(v, '', { type: k === 'outfit' ? 'color' : 'text' })
  return {
    view: label(title, node),
    get: () => {
      const value = required(node, title)
      return typeof v === 'number' ? +value : value
    },
  }
}

// Schematic only. The worker renders the final three-dimensional character.
function poseBoard(fields) {
  const canvas = el('canvas.pose', { width: 360, height: 230, 'aria-label': '角色姿态示意' })
  const ctx = canvas.getContext('2d')
  function draw() {
    const read = (key) => fields[key].get()
    ctx.clearRect(0, 0, canvas.width, canvas.height)
    ctx.save()
    ctx.translate(180, 104)
    const theta = (read('yaw') * Math.PI) / 180
    const facing = Math.cos(theta)
    const color = read('outfit')
    function line(x, y, a, b, tint, width) {
      ctx.beginPath()
      ctx.moveTo(x, y)
      ctx.lineTo(a, b)
      ctx.strokeStyle = tint
      ctx.lineCap = 'round'
      ctx.lineWidth = width
      ctx.stroke()
    }
    for (const side of [-1, 1]) {
      const arm = (read(side > 0 ? 'leftArm' : 'rightArm') * Math.PI) / 180
      const x = side * 24 * facing
      line(x, 8, x + side * 56 * Math.sin(arm) * facing, 8 + 56 * Math.cos(arm), color, 17)
      line(side * 12, 60, side * 12, 98, '#2a3450', 18)
    }
    line(0, 10, 0, 56, color, 50)
    line(0, -37, 0, -41, facing > 0 ? '#efba88' : '#482f2c', 82)
    if (facing > 0) {
      for (const side of [-1, 1]) {
        const x = side * 14 * facing - 22 * Math.sin(theta)
        line(x, -35, x, -35 - (read('expression') === 'surprise' ? 6 : 2), '#2a3450', 6)
      }
      const x = -25 * Math.sin(theta)
      line(x - 4, -20, x + 4, -20, '#482f2c', 2 + 11 * read('mouth'))
    }
    line(-31, -68, 31, -68, color, 24)
    ctx.restore()
  }
  for (const f of Object.values(fields)) f.view.addEventListener('input', draw)
  draw()
  return stack(canvas, p('即时姿态示意。制作后在任务中核对三维成图。'))
}
function markerBoard(rid, field, retarget) {
  const board = stack(p('正在加载首帧…'))
  const points = []
  const canvas = el('canvas.crop')
  const ctx = canvas.getContext('2d')
  const image = new Image()
  const labels = ['左肩', '左肘', '左腕', '右肩', '右肘', '右腕']
  const count = p('')
  function paint() {
    ctx.drawImage(image, 0, 0, canvas.width, canvas.height)
    points.forEach(([x, y], i) => {
      ctx.beginPath()
      ctx.arc(x * canvas.width, y * canvas.height, 14, 0, 2 * Math.PI)
      ctx.fillStyle = '#194e3e'
      ctx.fill()
      ctx.strokeStyle = 'white'
      ctx.lineWidth = 3
      ctx.stroke()
      ctx.fillStyle = 'white'
      ctx.font = 'bold 16px sans-serif'
      ctx.textAlign = 'center'
      ctx.fillText(i + 1, x * canvas.width, y * canvas.height + 5)
    })
    count.textContent =
      '已选 ' +
      points.length +
      ' 点' +
      (retarget && labels[points.length] ? '，请点选角色的' + labels[points.length] : '')
  }
  canvas.onclick = (e) => {
    if (points.length >= (retarget ? 6 : 32)) return
    const rect = canvas.getBoundingClientRect()
    points.push(
      [(e.clientX - rect.x) / rect.width, (e.clientY - rect.y) / rect.height].map((v) =>
        Number(v.toFixed(4)),
      ),
    )
    field.set(points)
    paint()
  }
  api('media/' + id(rid) + '/file', { file: true })
    .then(async (data) => {
      const url = URL.createObjectURL(data)
      try {
        image.src = url
        await image.decode()
        canvas.width = 700
        canvas.height = Math.max(1, Math.min(2000, Math.round((700 * image.height) / image.width)))
        paint()
        board.replaceChildren(
          canvas,
          row(
            count,
            btn('撤销上点', () => {
              points.pop()
              field.set(points)
              paint()
            }),
          ),
        )
      } finally {
        URL.revokeObjectURL(url)
      }
    })
    .catch((error) => board.replaceChildren(empty('首帧不可用。' + error.message)))
  return board
}
function operationForm(op, spec, initial, theme) {
  if (!op || !spec) return { view: p('统筹将依据需求与已有素材安排工序。'), read: () => undefined }
  const inputs = [...initial]
  const sourceList = stack()
  const template = { ...spec.example }
  if (op === 'scene' || op === 'model3d') {
    if (theme) template.theme = theme
    template.season = 'summer'
  }
  if (['scene', 'character', 'pose', 'turntable'].includes(op)) template.transparent = false
  const fields = Object.fromEntries(Object.entries(template).map(([k, v]) => [k, control(op, k, v)]))
  const extras = raw({})
  const before = stack()
  const render = () => {
    sourceList.replaceChildren(
      ...inputs.map((m, i) =>
        box(
          'line',
          thumb(m.renditionId),
          bold(i + 1),
          copy(m.renditionId),
          btn('预览', () => preview(m.renditionId)),
          btn(
            '移除',
            () => {
              inputs.splice(i, 1)
              render()
            },
            'icon',
            'close',
          ),
        ),
      ),
    )
    before.replaceChildren()
    if (inputs[0] && ['motion', 'retarget'].includes(op) && fields.markers) {
      before.append(
        more('在第一帧点选标记', markerBoard(inputs[0].renditionId, fields.markers, op === 'retarget')),
      )
    }
    if (inputs[0] && op === 'derive') {
      before.append(
        more(
          '从原图框选裁切边界',
          regionPicker(inputs[0].renditionId, (rect) => fields.box.set(rect || [0, 0, 1, 1])),
        ),
      )
    }
  }
  function add(m) {
    if (inputs.length >= spec.maxInputs) throw new Error('此工序最多使用 ' + spec.maxInputs + ' 份素材')
    inputs.push(m)
    render()
  }
  render()
  const view = stack(
    p(spec.description),
    spec.configured === false && el('span.problem', {}, '此环境未启用该能力，请选用其他工序。'),
    !!spec.maxInputs &&
      stack(
        row(
          bold('输入素材 ' + spec.minInputs + '–' + spec.maxInputs + ' 份'),
          btn('选择素材', () => chooseMedia(add)),
          btn('从本机导入', () => upload(add)),
        ),
        sourceList,
        before,
      ),
    op === 'pose' && poseBoard(fields),
    grid(Object.values(fields).map((f) => f.view)),
    op === 'external-search' && p('使用 Openverse 搜索时，结果来自 Openverse API，本站未获其背书。'),
    op !== 'external-search' &&
      more(
        '补充参数',
        p('可填写此工序支持的参数，例如 {"width":640,"height":480}。表单中的同名设置优先。'),
        extras,
      ),
  )
  function read(useDependencies = false) {
    if (spec.configured === false) throw new Error('此环境未启用该能力')
    if ((!useDependencies && inputs.length < spec.minInputs) || inputs.length > spec.maxInputs)
      throw new Error('输入素材数量不符合工序要求')
    const params = {
      ...parse(extras),
      ...Object.fromEntries(Object.entries(fields).map(([k, f]) => [k, f.get()])),
    }
    if (op === 'external-search' && !params.publicQuery)
      throw new Error('联网检索前请勾选允许发送公开查询词')
    return { operation: op, params, inputs: inputs.map((m) => m.renditionId) }
  }
  return { view, read }
}

function specialistReview(expert) {
  const { specialist, instruction, verified, missing, conflicts, advisory } = expert
  const opinion = advisory?.result
  const title = specialist + ' · ' + missing.length + ' 项待补 / ' + conflicts.length + ' 处冲突'
  return more(
    title,
    p(instruction),
    p('待补 ' + (missing.map(human).join('、') || '无')),
    p('冲突 ' + (conflicts.map(human).join('、') || '无')),
    Object.keys(verified).length ? json(verified, '已核事实') : p('暂无已核事实'),
    opinion &&
      box(
        'nested.stack',
        bold('本机模型意见 · ' + advisory.model),
        p(opinion.design),
        p('依据 ' + opinion.rationale),
        opinion.verification.length > 0 && p('建议核对 ' + opinion.verification.join('、')),
        opinion.missing.length > 0 && p('建议补充 ' + opinion.missing.join('、')),
      ),
  )
}

function planDialog(plan) {
  const items = plan.items.map((item) => ({ item, node: check(true) }))
  const budget = input('', '本地免费任务可留空')
  const dialog = modal(
    '核对制作计划',
    stack(
      row(copy(plan.planId), p('费用上限 ' + cost(plan.capMinor, plan.currency))),
      gaps(plan.gaps),
      plan.advice?.notes?.map(p),
      plan.advice?.specialists?.map(specialistReview),
      items.map(({ item, node }) =>
        box(
          'nested',
          row(tick(node, item.key), bold(item.operation), p(item.owner)),
          item.skills?.length ? row(item.skills.map((s) => code(s))) : null,
          gaps(item.gaps),
          json(item, '参数与依赖'),
        ),
      ),
      label('预算编号', budget),
      json(plan, '完整计划与摘要'),
      primary('提交选中项', async () => {
        const selectedItems = items.filter((x) => x.node.checked).map((x) => x.item.key)
        if (!selectedItems.length) throw new Error('请至少勾选一项')
        const job = await post(
          'jobs',
          compact({
            planId: plan.planId,
            planHash: plan.planHash,
            selectedItems,
            budgetRef: budget.value.trim(),
          }),
        )
        dialog.close()
        navigate('job', { jobId: job.jobId })
      }),
    ),
    true,
  )
}
export async function studio({
  brief = '',
  assetId = '',
  themes = [],
  operation = '',
  media = [],
} = {}) {
  const caps = await api('capabilities')
  const ops = { ...caps.operations, 'external-search': external }
  const description = area(brief, '交付物、主体、动作和机位，例如「做一组未来农场咖啡站的日夜空镜」')
  const purposeNode = purpose(),
    asset = input(assetId, '可留空')
  const topics = Object.values(themeNames).map((title) => ({
    title,
    node: check(themes.includes(title)),
  }))
  const op = select(
    { '': '自动规划', ...Object.fromEntries(Object.entries(ops).map(([k, v]) => [k, v.title])) },
    operation,
  )
  const holder = stack()
  const batch = stack()
  const constraints = raw({})
  const localExperts = check()
  let current,
    number = 0
  function change() {
    const selected = topics.find((t) => t.node.checked)?.title
    const theme = Object.keys(themeNames).find((k) => themeNames[k] === selected)
    current = operationForm(op.value, ops[op.value], ops[op.value]?.maxInputs ? media : [], theme)
    holder.replaceChildren(current.view)
  }
  op.onchange = change
  change()
  const add = () => {
    const result = current.read(batch.children.length > 0)
    if (!result) throw new Error('请先选择具体工序')
    const key = input('step' + ++number)
    const deps = input(
      result.inputs.length < ops[op.value].minInputs ? batch.lastElementChild?.data().key : '',
      '可填此前的步骤编号',
    )
    const block = box(
      'nested',
      box(
        'between',
        bold(ops[op.value].title),
        btn('移除', () => block.remove(), 'simple'),
      ),
      grid(label('步骤编号', key), label('依赖步骤', deps)),
      json(result, '已保存的参数'),
    )
    block.data = () => ({ ...result, key: required(key, '步骤编号'), dependsOn: array(deps.value) })
    batch.append(block)
  }
  const plan = primary(
    '生成计划',
    async () => {
      const outputs = Array.from(batch.children, (n) => n.data())
      if (!outputs.length && op.value) outputs.push({ key: 'step1', ...current.read() })
      if (outputs.length && !description.value.trim())
        description.value = outputs.map((x) => ops[x.operation].title).join('、')
      const data = await post(
        'plans',
        compact({
          brief: required(description, '制作需求'),
          purpose: purposeNode.value,
          themes: topics.filter((t) => t.node.checked).map((t) => t.title),
          assetId: asset.value.trim(),
          outputs: outputs.length ? outputs : undefined,
          hardConstraints: parse(constraints),
          localExperts: caps.localExperts === true && localExperts.checked ? true : undefined,
        }),
      )
      planDialog(data)
    },
    'next',
  )
  return stack(
    heading(
      '制作中心',
      btn('已存计划', storedPlans),
      btn('任务记录', () => navigate('jobs'), '', 'jobs'),
    ),
    box(
      'editor',
      stack(
        section(
          '交付需求',
          label('简述制作目标', description),
          grid(label('使用目的', purposeNode), label('关联档案', asset)),
          row(
            btn('选择档案', () =>
              chooseAsset((a) => {
                asset.value = a.assetId
              }),
            ),
          ),
          bold('主题专长'),
          row(topics.map((t) => tick(t.node, t.title))),
          more('硬性条件', constraints),
          caps.localExperts === true &&
            stack(
              tick(localExperts, '邀请本机模型参与专业复核'),
              p('将制作简述和核对项交给服务器上的本地模型。模型仅提供建议。'),
            ),
          p(ownership),
        ),
        section(
          '制作清单',
          p('单项直接生成计划。用「加入清单」组合多项，清单有内容时仅提交已加入的步骤。'),
          batch,
          plan,
        ),
      ),
      section(
        '专业工序',
        label('工序选择', op),
        holder,
        row(btn('加入清单', add, '', 'add')),
        more(
          '专业方法与能力版本',
          caps.themes.map((x) =>
            box(
              'nested',
              bold(x.name + ' · ' + x.reviewer),
              p(x.steps.join(' → ')),
              p('验收示例 ' + x.accept),
              p('反例 ' + x.reject),
            ),
          ),
          json(caps, '查看能力定义'),
        ),
      ),
    ),
  )
}

function storedPlans() {
  const records = modal(
    '已存计划',
    paged('plans', (items) =>
      items.length
        ? stack(
            items.map((x) =>
              box(
                'line',
                stack(bold(x.brief), p(time(x.createdAt))),
                btn('查看计划', () => {
                  records.close()
                  planDialog(x)
                }),
              ),
            ),
          )
        : empty('还没有制定计划。'),
    ),
    true,
  )
}
function cost(amount, currency) {
  if (amount == null) return '待核定'
  return (currency || 'CNY') + ' ' + (amount / 100).toFixed(2)
}
export function jobList(items) {
  return items.length
    ? stack(
        items.map((j) =>
          box(
            'line',
            stack(
              bold(j.brief || (j.steps || []).map((x) => x.operation).join(' · ') || short(j.jobId)),
              p(time(j.createdAt) + ' · ' + short(j.jobId)),
            ),
            badge(j.status),
            btn('查看任务', () => navigate('job', { jobId: j.jobId }), 'simple', 'next'),
          ),
        ),
      )
    : empty('尚未创建制作任务。')
}
export function jobs() {
  return stack(
    heading('任务记录', can('editor') && primary('新建制作', () => navigate('studio'), 'add')),
    paged('jobs', (items) => box('panel', jobList(items))),
  )
}
function report(job, step) {
  const r = step.report
  if (!r.candidates) return json(r, '检查报告')
  return stack(
    bold(r.source + ' · ' + r.status),
    p(r.reason || '检索结果可按需导入。'),
    r.candidates.map((item, index) => {
      const target = stack()
      return box(
        'nested',
        bold(item.title),
        p(
          [item.author, item.date, item.width && item.width + ' × ' + item.height]
            .filter(Boolean)
            .join(' · '),
        ),
        p(item.page || item.url),
        can('editor') &&
          item.downloadable !== false &&
          btn('导入素材库', async () => {
            const data = await post('imports', { jobId: job.jobId, key: step.key, index })
            target.replaceChildren(mediaCard(data))
          }),
        '',
        target,
      )
    }),
  )
}
function reel(items) {
  const area = stack()
  const range = input(0, '', { type: 'range', min: 0, max: items.length - 1, step: 1 })
  const images = items.map((m) => thumb(m.renditionId))
  const repaint = () => area.replaceChildren(images[+range.value])
  range.oninput = repaint
  repaint()
  return stack(area, label('拖动浏览序列', range))
}
function reconcile(jobId, step) {
  const outcome = select({ '': '请选择核对结果', 'not-accepted': '服务未受理', accounted: '已计入原单' })
  const cost = input('', '实际分数', { type: 'number', min: 0, max: step.capMinor, step: 1 })
  const evidence = area('', '填写原始回执或核对记录')
  const dialog = modal(
    '核销原单',
    stack(
      p('仅依据服务方原始记录结算。未受理时填写 0 分，未查明时请保留预占。'),
      label('原单状态', outcome),
      label('实际费用（分）', cost),
      label('核对依据', evidence),
      primary('确认核销', async () => {
        const body = {
          key: step.key,
          actualMinor: Number(required(cost, '实际费用')),
          outcome: required(outcome, '原单状态'),
          evidence: required(evidence, '核对依据'),
        }
        await post('jobs/' + id(jobId) + '/reconcile', body)
        dialog.close()
        navigate('job', { jobId })
      }),
    ),
  )
}
export function job({ jobId }) {
  const container = stack()
  let timer,
    refreshIndex = 0
  async function refresh() {
    clearTimeout(timer)
    const index = ++refreshIndex
    const j = await api('jobs/' + id(jobId))
    if (index !== refreshIndex) return
    const inFlight = ['running', 'queued'].includes(j.status)
    const result = (j.steps || []).flatMap((s) => s.results || [])
    const selected = new Map()
    function attach(existing) {
      if (!selected.size) throw new Error('请先勾选候选素材')
      const media = Array.from(selected.values())
      if (existing) chooseAsset((a) => navigate('asset', { assetId: a.assetId, tab: 'edit', media }))
      else navigate('new', { media })
    }
    function action(path, title) {
      return reason(title, async (reason) => {
        const next = await post('jobs/' + id(jobId) + '/' + path, { reason })
        navigate('job', { jobId: next.jobId || jobId })
      })
    }
    container.replaceChildren(
      heading(
        '任务详情',
        btn('任务记录', () => navigate('jobs')),
        btn('刷新', refresh, '', 'refresh'),
      ),
      section(
        j.brief || '制作任务',
        row(copy(jobId), badge(j.status), p(time(j.createdAt))),
        p('上限 ' + cost(j.capMinor, j.currency) + ' · 实际 ' + cost(j.actualMinor, j.currency)),
        gaps(j.gaps),
        json(j, '完整任务与费用回执'),
        row(
          inFlight && can('editor') && btn('取消任务', () => action('cancel', '取消任务'), 'danger'),
          ['failed', 'partial'].includes(j.status) &&
            can('editor') &&
            btn('仅重试失败项', () => action('retry', '重试失败项')),
          j.status === 'unknown' && p('结果未知。请保留原任务并核对回执。'),
        ),
      ),
      ...j.steps.map((step) =>
        section(
          step.key + ' · ' + step.operation,
          row(badge(step.status), step.receiptId && copy(step.receiptId)),
          step.error && el('span.problem', {}, step.error),
          gaps(step.gaps),
          step.report && report(j, step),
          step.receiptId &&
            ['failed', 'completed'].includes(step.status) &&
            btn('查看执行回执', async () => {
              const receipt = await api('receipts/' + id(step.receiptId))
              modal('执行回执', el('pre', {}, JSON.stringify(receipt, null, 2)))
            }),
          can() && step.status === 'unknown' && btn('核销原单', () => reconcile(jobId, step)),
          ['turntable', 'retarget'].includes(step.operation) && step.results?.length
            ? reel(step.results)
            : null,
          step.results?.length
            ? box(
                'tiles',
                step.results.map((m) => {
                  const pick = check()
                  pick.onchange = () => {
                    if (pick.checked) selected.set(m.renditionId, m)
                    else selected.delete(m.renditionId)
                  }
                  return stack(mediaCard(m), !inFlight && can('editor') && tick(pick, '加入所选'))
                }),
              )
            : null,
        ),
      ),
      result.length && !inFlight && can('editor')
        ? box(
            'savebar',
            btn('加入已有档案', () => attach(true)),
            primary('用所选新建档案', () => attach(false)),
          )
        : row(),
    )
    if (inFlight)
      timer = setTimeout(() => {
        if (container.isConnected) refresh().catch((error) => notify(error.message, true))
      }, 3000)
  }
  return refresh().then(() => container)
}
