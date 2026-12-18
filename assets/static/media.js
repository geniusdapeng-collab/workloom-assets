import {
  api,
  array,
  bold,
  box,
  btn,
  can,
  check,
  compact,
  copy,
  digest,
  el,
  empty,
  gaps,
  grid,
  heading,
  icon,
  id,
  input,
  json,
  kinds,
  label,
  loading,
  modal,
  more,
  navigate,
  notify,
  origins,
  p,
  paged,
  post,
  primary,
  purpose,
  row,
  run,
  section,
  select,
  short,
  stack,
  tick,
} from './kit.js'
import { viewer } from './viewer.js'

export const ownership = '按平台约定，生成图片归用户所有。创作者负责图片、视频的使用。'
const fileOf = (rid) => api('media/' + id(rid) + '/file', { file: true })
const urls = new Map()
function bind(node, blob) {
  const url = URL.createObjectURL(blob)
  urls.set(node, url)
  node.src = url
}
new MutationObserver(() => {
  for (const [node, url] of urls) {
    if (!node.isConnected) {
      URL.revokeObjectURL(url)
      urls.delete(node)
    }
  }
}).observe(document.body, { childList: true, subtree: true })

const thumbs = new IntersectionObserver(
  (entries) => {
    for (const { target, isIntersecting } of entries) {
      if (!isIntersecting) continue
      thumbs.unobserve(target)
      fileOf(target.dataset.rid)
        .then((blob) => {
          if (!target.isConnected) return
          if (!blob.type.startsWith('image/')) {
            target.replaceChildren(icon('media'), blob.type.split('/')[0])
            return
          }
          const image = el('img', {
            alt: target.title,
            decoding: 'async',
            error() {
              target.replaceChildren('无法显示')
            },
          })
          bind(image, blob)
          target.replaceChildren(image)
        })
        .catch((error) => {
          target.title = error.message
          target.replaceChildren('预览不可用')
        })
    }
  },
  { rootMargin: '100px' },
)
export function thumb(rid, desc = '素材预览') {
  if (!rid) return box('thumb', icon('media'))
  const tile = el('div.thumb', { 'data-rid': rid, title: desc }, el('span.spinner'))
  thumbs.observe(tile)
  return tile
}
export function download(blob, name) {
  const url = URL.createObjectURL(blob)
  const link = el('a', { download: name, href: url })
  link.click()
  setTimeout(() => URL.revokeObjectURL(url), 30000)
}
export async function checkedFile(path, expected) {
  if (!path.startsWith('/v1/')) throw new Error('文件地址必须来自本站')
  const blob = await api(path.slice(4), { file: true })
  if (!expected || (await digest(await blob.arrayBuffer())) !== expected)
    throw new Error('文件摘要缺失或不匹配')
  return blob
}

export function mediaCard(m, onChoose, labelText = '选用') {
  const title = m.name || m.metadata?.name || m.role || short(m.renditionId)
  const caption = [m.role, origins[m.origin] || m.origin, m.mime].filter(Boolean).join(' · ')
  return box(
    'tile',
    el(
      'button.preview',
      {
        type: 'button',
        'aria-label': '预览 ' + title,
        click(e) {
          run(e.currentTarget, () => preview(m.renditionId))
        },
      },
      thumb(m.renditionId, title),
    ),
    box(
      'tileInfo',
      bold(title),
      p(caption),
      m.score != null && p('匹配度 ' + Number(m.score).toFixed(3)),
      row(copy(m.renditionId), onChoose && btn(labelText, () => onChoose(m), 'accent')),
    ),
  )
}
export function mediaGrid(items, onChoose, title) {
  return items.length
    ? box(
        'tiles',
        items.map((m) => mediaCard(m, onChoose, title)),
      )
    : empty('暂无素材。导入本地文件，或从制作中心生成一组新素材。')
}
export async function preview(rid) {
  const m = await api('media/' + id(rid))
  const stage = box('stage', loading())
  const nested = !!document.querySelector('dialog[open]')
  const dialog = modal(
    m.name || m.role || '素材详情',
    stack(
      stage,
      row(
        copy(rid, '素材编号'),
        m.sourceId && copy(m.sourceId, '资料编号'),
        btn('下载原件', async () => {
          const blob = await checkedFile('/v1/media/' + id(rid) + '/file', m.sha256)
          download(blob, filename(m))
        }),
        !nested &&
          can('editor') &&
          btn(
            '用于制作',
            () => {
              dialog.close()
              navigate('studio', { media: [m] })
            },
            'accent',
          ),
        !nested &&
          m.mime?.startsWith('image/') &&
          btn('以图搜图', () => {
            dialog.close()
            navigate('search', { reference: m })
          }),
      ),
      m.analysis?.text &&
        more(
          '查看文字与原文位置',
          el('pre', {}, m.analysis.text),
          json(m.analysis.claims || m.analysis.pages || []),
        ),
      json({ ...m, analysis: undefined }, '来源、制作参数与文件摘要'),
    ),
    true,
  )
  try {
    if (!/^(image|audio|video)\/|^model\/gltf-binary/.test(m.mime || '')) {
      stage.replaceChildren('文档和数据文件请下载查看。')
      return
    }
    const blob = await fileOf(rid)
    if (!dialog.open) return
    if (m.mime === 'model/gltf-binary') {
      stage.replaceChildren(viewer(await blob.arrayBuffer()))
      return
    }
    const node = el(m.mime.startsWith('image/') ? 'img' : m.mime.split('/')[0], {
      alt: m.name || '作品预览',
      controls: true,
      error() {
        stage.replaceChildren('浏览器无法预览此格式')
      },
    })
    stage.replaceChildren(node)
    bind(node, blob)
  } catch (error) {
    stage.replaceChildren(error.message)
  }
}
export function filename(m) {
  const ext =
    { 'model/gltf-binary': 'glb', 'application/json': 'json', 'audio/wav': 'wav', 'image/jpeg': 'jpg' }[
      m.mime
    ] ||
    m.mime?.split('/').at(-1) ||
    'dat'
  return (m.name || m.renditionId).replace(/[^\p{L}\p{N}_.-]/gu, '_').slice(0, 120) + '.' + ext
}
export function chooseMedia(callback) {
  const chooser = modal(
    '选择素材',
    paged(
      'media',
      (items) =>
        mediaGrid(items, (m) => {
          callback(m)
          chooser.close()
        }),
      16,
    ),
    true,
  )
}
async function encode(file) {
  const bytes = new Uint8Array(await file.arrayBuffer())
  const strings = []
  for (let n = 0; n < bytes.length; n += 0x4000) {
    strings.push(String.fromCharCode(...bytes.subarray(n, n + 0x4000)))
  }
  return { sha256: await digest(bytes), base64: btoa(strings.join('')) }
}
export function upload(onMedia) {
  const file = el('input', { type: 'file', multiple: true })
  const source = input('', '可选，例：春季包装 / 拍摄批次 03')
  const type = select({
    '': '自动识别文件类别',
    ...Object.fromEntries(Object.entries(origins).slice(0, 4)),
  })
  const history = stack()
  const progress = el('progress', { value: 0, max: 1 })
  const accepted = new Set()
  const submit = primary(
    '导入所选文件',
    async () => {
      const files = Array.from(file.files).filter((f) => !accepted.has(f))
      if (!files.length) throw new Error('请选择要导入的文件')
      progress.max = files.length
      progress.value = 0
      file.disabled = type.disabled = source.disabled = true
      let successes = 0
      try {
        for (const f of files) {
          if (!dialog.open) break
          const line = row(f.name, el('span.spinner'))
          history.append(line)
          try {
            if (!f.size || f.size > 32 * 1024 * 1024) throw new Error('文件为空或超过 32 MiB')
            const { base64, sha256 } = await encode(f)
            const mime = f.type === 'audio/x-wav' ? 'audio/wav' : f.type || 'application/octet-stream'
            const origin =
              type.value ||
              (mime.startsWith('image')
                ? 'photo'
                : /^(audio|video)/.test(mime)
                  ? 'recording'
                  : 'document')
            const ticket = await post('uploads', {
              name: f.name,
              mime,
              bytes: f.size,
              sha256,
              source: source.value.trim() || f.name,
              origin,
            })
            const m = await post('uploads/' + id(ticket.uploadId) + '/complete', { base64 })
            accepted.add(f)
            successes++
            line.replaceChildren(
              f.name,
              bold('已导入'),
              copy(m.renditionId),
              btn('查看', () => preview(m.renditionId)),
            )
            if (onMedia && dialog.open) {
              try {
                onMedia(m)
              } catch (error) {
                line.append(el('span.problem', {}, '未加入当前选择。' + error.message))
              }
            }
          } catch (error) {
            line.replaceChildren(f.name, el('span.problem', {}, error.message))
          }
          progress.value++
        }
      } finally {
        file.disabled = type.disabled = source.disabled = false
      }
      notify('本批已导入 ' + successes + ' / ' + files.length + ' 份')
    },
    'upload',
  )
  const dialog = modal(
    '导入资料',
    stack(
      p('图片、文档、录音和视频可多选。再次导入会跳过本次已成功的文件。'),
      label('选择文件', file),
      label('资料类别', type),
      label('来源备注', source),
      p(ownership),
      progress,
      history,
      row(
        submit,
        btn('完成', () => dialog.close()),
      ),
    ),
  )
}
export function mediaPage() {
  const content = stack()
  function refresh() {
    content.replaceChildren(paged('media', (items) => mediaGrid(items)))
  }
  refresh()
  return stack(
    heading(
      '素材库',
      btn('以图搜图', () => navigate('search'), '', 'search'),
      btn('刷新', refresh, '', 'refresh'),
    ),
    p(ownership),
    content,
  )
}

// Pointer positions are mapped to the displayed image, after browser orientation handling.
export function regionPicker(rid, onChange) {
  const panel = stack(loading())
  const coords = input('', '左, 上, 宽, 高')
  const canvas = el('canvas.crop')
  const ctx = canvas.getContext('2d')
  const image = new Image()
  let origin = null
  function paint(rect) {
    ctx.drawImage(image, 0, 0, canvas.width, canvas.height)
    if (!rect) return
    const px = rect.map((v, i) => v * (i % 2 ? canvas.height : canvas.width))
    ctx.fillStyle = '#eaa24345'
    ctx.strokeStyle = '#ffbb56'
    ctx.lineWidth = 4
    ctx.fillRect(...px)
    ctx.strokeRect(...px)
  }
  function set(rect) {
    if (
      rect &&
      (rect.length !== 4 ||
        rect.some((v) => isNaN(v) || v < 0 || v > 1) ||
        !rect[2] ||
        !rect[3] ||
        rect[0] + rect[2] > 1 ||
        rect[1] + rect[3] > 1)
    ) {
      notify('选区无效，已清空。请在图片范围内框选。', true)
      rect = null
    }
    coords.value = rect?.join(', ') || ''
    onChange(rect)
    paint(rect)
  }
  function point(e) {
    const b = canvas.getBoundingClientRect()
    return [(e.clientX - b.x) / b.width, (e.clientY - b.y) / b.height].map((v) =>
      Math.min(1, Math.max(0, v)),
    )
  }
  function rectangle(e) {
    const [x, y] = point(e)
    const [u, v] = origin
    const rect = [Math.min(x, u), Math.min(y, v), Math.abs(x - u), Math.abs(y - v)]
    return rect[2] * rect[3] > 0.00001 ? rect.map((v) => Math.floor(v * 10000) / 10000) : null
  }
  canvas.onpointerdown = (e) => {
    canvas.setPointerCapture(e.pointerId)
    origin = point(e)
  }
  canvas.onpointermove = (e) => {
    if (origin) paint(rectangle(e))
  }
  canvas.onpointerup = (e) => {
    if (origin) set(rectangle(e))
    origin = null
  }
  canvas.onpointercancel = () => {
    origin = null
    set(null)
  }
  coords.onchange = () => set(coords.value ? array(coords.value).map(Number) : null)
  fileOf(rid)
    .then(async (blob) => {
      if (!panel.isConnected) return
      const url = URL.createObjectURL(blob)
      try {
        image.src = url
        await image.decode()
        canvas.width = Math.min(image.width, 1000)
        canvas.height = Math.max(1, Math.round((image.height * canvas.width) / image.width))
        paint()
        panel.replaceChildren(
          canvas,
          label('拖动框选，或输入归一化坐标', coords),
          btn('使用整图', () => set(null)),
        )
      } finally {
        URL.revokeObjectURL(url)
      }
    })
    .catch((error) => panel.replaceChildren(empty('无法框选。' + error.message)))
  return panel
}

export function searchPage({ reference, text: initial = '' } = {}) {
  const text = input(initial, '输入主体、构图或颜色，例如「江对岸夜景，右侧留白」')
  const intent = select({
    '': '综合匹配',
    'same-product-new-package': '同款新版包装',
    exact: '指定实物或地点',
    style: '相似构图与氛围',
    source: '追查图片来源',
  })
  const use = purpose()
  const scope = check(true)
  const fields = {
    lookId: '造型编号',
    capacity: '容量',
    aspect: '画幅（16:9）',
    skuId: 'SKU',
    packId: '包装版',
    view: '视角',
    spaceId: '空间编号',
    cameraId: '机位',
    stateId: '时段或状态',
  }
  const inputs = Object.fromEntries(Object.keys(fields).map((k) => [k, input()]))
  const kind = select({ '': '不限类型', ...kinds })
  const source = select({ '': '不限来源', ...origins })
  const clearArea = select({ '': '不限', left: '左侧', right: '右侧', top: '上方' })
  const chosen = stack()
  const output = stack(empty('输入关键词或选择参考图，即可在库内查找。'))
  let ref, region
  function choose(m) {
    ref = m
    region = null
    chosen.replaceChildren()
    if (m)
      chosen.append(
        row(
          copy(m.renditionId),
          btn('移除参考', () => choose()),
        ),
        regionPicker(m.renditionId, (rect) => {
          region = rect
        }),
      )
  }
  if (reference) choose(reference)
  const submit = primary(
    '查找素材',
    async () => {
      const must = compact({
        ...Object.fromEntries(Object.entries(inputs).map(([k, n]) => [k, n.value.trim()])),
        kind: kind.value,
        origin: source.value,
      })
      if (!ref && !text.value.trim() && !Object.keys(must).length)
        throw new Error('请填写检索条件，或选择一张参考图')
      if (intent.value === 'same-product-new-package' && (!must.skuId || !must.packId)) {
        inputs.skuId.closest('details').open = true
        throw new Error('同款新版包装需填写目标 SKU 和包装版本')
      }
      const reference = ref && compact({ renditionId: ref.renditionId, regionNormalized: region })
      const data = await post(
        'search',
        compact({
          text: text.value.trim(),
          intent: intent.value,
          must,
          prefer: compact({ clearArea: clearArea.value }),
          purpose: use.value,
          limit: 20,
          reference,
          scope: scope.checked ? 'workspace' : 'authorized-library',
        }),
      )
      output.replaceChildren(
        heading('匹配结果'),
        gaps(data.gaps) ||
          p(data.bounded ? '本次只在候选窗口内排序，请补充精确条件缩小范围。' : '候选按匹配顺序展示。'),
        data.eligible?.length
          ? box(
              'tiles',
              data.eligible.map((m) =>
                stack(
                  mediaCard(m, choose, '作参考'),
                  row(
                    m.assetId && btn('打开档案', () => navigate('asset', { assetId: m.assetId })),
                    json(m, '排序依据'),
                  ),
                ),
              ),
            )
          : empty('未找到符合条件的素材。可以调整条件、补采，或按需查找外部线索。'),
      )
    },
    'search',
  )
  text.onkeydown = (e) => {
    if (e.key === 'Enter' && !e.isComposing) submit.click()
  }
  return stack(
    heading(
      '专业搜图',
      can('editor') && btn('联网找图', () => navigate('studio', { operation: 'external-search' })),
    ),
    box(
      'split',
      section(
        '检索条件',
        label('文字描述', text),
        label('查找目的', intent),
        row(
          btn('选择参考图', () => chooseMedia(choose)),
          can('editor') && btn('从本机导入', () => upload(choose)),
        ),
        chosen,
        more(
          '精确条件与构图偏好',
          grid(
            label('档案类型', kind),
            label('来源', source),
            Object.entries(fields).map(([k, v]) => label(v, inputs[k])),
            label('留白偏好', clearArea),
          ),
        ),
        label('用途', use),
        tick(scope, '包含工作区候选素材'),
        submit,
      ),
      output,
    ),
  )
}
