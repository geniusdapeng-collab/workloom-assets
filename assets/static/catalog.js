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
  icon,
  id,
  input,
  json,
  kinds,
  label,
  list,
  me,
  modal,
  more,
  navigate,
  notify,
  p,
  paged,
  parse,
  post,
  primary,
  purposes,
  raw,
  reason,
  required,
  row,
  section,
  select,
  stack,
  states,
  tabs,
  tick,
  time,
} from './kit.js'
import { chooseMedia, preview, thumb, upload } from './media.js'

const profiles = {
  character: {
    roleId: '角色编号',
    lookId: '造型版',
    setId: '定妆套图',
    performer: '扮演者关系',
    personality: '角色性格',
    expression: '表情',
    pose: '动作',
    outfit: '发型、服饰与配饰',
    voiceStyle: '说话风格',
    continuity: '连续性要求',
  },
  product: {
    brand: '品牌或服务商',
    series: '系列',
    spuId: '产品族',
    skuId: 'SKU',
    packId: '包装版',
    material: '材质',
    capacity: '容量',
    scale: '尺寸',
    serviceSteps: '服务步骤',
    restrictions: '适配范围与限制',
  },
  scene: {
    location: '地点或设定',
    spaceId: '空间编号',
    stateId: '装修或状态版',
    viewId: '视图编号',
    cameraId: '机位',
    direction: '朝向',
    season: '季节与气候',
    light: '时段与光照',
    geometry: '门窗与空间关系',
    protect: '地标保护范围',
  },
  collection: { conditions: '搭配条件', channel: '适用通道', substitutes: '可替代项' },
}
const categories = {
  product: '标准商品',
  service: '服务',
  food: '食品',
  equipment: '设备',
  apparel: '服饰',
}
const truths = { pending: '待核实', verified: '真实资料', fiction: '虚构设定' }
const faceLabels = {
  front: '正面',
  side: '侧面',
  back: '背面',
  label: '标签',
  reverse: '反打',
  process: '过程',
  arrival: '到店',
  result: '结果',
}

export function assetCard(a, selection) {
  const media = a.content?.media || []
  const ref = media.at(0)?.renditionId
  const control = el(
    'button.preview',
    {
      type: 'button',
      click: () => navigate('asset', { assetId: a.assetId }),
      'aria-label': '打开 ' + a.name,
    },
    ref ? thumb(ref, a.name) : box('placeholder.' + a.kind, icon(a.kind)),
    box('corner', badge(a.status)),
  )
  const meta = [kinds[a.kind], a.seq > 0 && 'v' + a.seq, media.length + ' 份素材'].filter(Boolean)
  return box(
    'tile',
    control,
    box(
      'tileInfo',
      box('between', bold(a.name), selection),
      p(meta.join(' · ')),
      a.gaps?.length ? el('span.problem', {}, a.gaps.length + ' 项待补') : p(a.owner || ''),
    ),
  )
}
function batch(selected, refresh) {
  if (!selected.size) throw new Error('请先勾选档案')
  const owner = input(),
    key = input('', '例如 brand'),
    value = input()
  const modalNode = modal(
    '批量修订',
    stack(
      p('已选 ' + selected.size + ' 份档案。更新将创建新草稿，同时保留此前已发布版本。'),
      label('分配给', owner, '留空保持当前负责人'),
      grid(label('修订字段', key), label('统一值', value)),
      primary('保存批量修订', async () => {
        if (!owner.value.trim() && !key.value.trim()) throw new Error('请填写负责人或修订字段')
        const fields = key.value.trim() ? { [key.value.trim()]: required(value, '统一值') } : {}
        const items = [...selected].map((a) =>
          compact({ draftId: a.draftId, etag: a.etag, owner: owner.value.trim(), fields }),
        )
        await post('batch', { items })
        modalNode.close()
        refresh()
        notify('已保存 ' + items.length + ' 份草稿')
      }),
    ),
  )
}
export function library({ review = false, choose, kind = '' } = {}) {
  const q = input('', '名称、别名、SKU 或编号')
  const category = select({ '': '所有类型', ...kinds }, kind)
  const owner = input('', '负责人')
  const status = select(
    {
      '': '所有状态',
      draft: states.draft,
      verified: states.verified,
      published: states.published,
      returned: states.returned,
      disabled: states.disabled,
    },
    review ? 'draft' : '',
  )
  const body = stack()
  function refresh() {
    const path =
      'assets?' +
      new URLSearchParams(
        compact({
          q: q.value.trim(),
          kind: category.value,
          owner: owner.value.trim(),
          status: status.value,
        }),
      )
    body.replaceChildren(
      paged(path, (items) => {
        if (!items.length) return empty('当前条件下没有档案。可以调整筛选，或从新建档案开始。')
        if (choose)
          return stack(
            items.map((a) =>
              box(
                'line',
                thumb(a.content?.media?.[0]?.renditionId),
                stack(bold(a.name), p(kinds[a.kind] + ' · ' + a.assetId)),
                badge(a.status),
                btn('选择', () => choose(a)),
              ),
            ),
          )
        const selected = new Set()
        const multi = btn('批量修订', () => batch(selected, refresh))
        return stack(
          can('editor') && !review && row(multi),
          box(
            'tiles',
            items.map((a) => {
              if (!can('editor') || review || a.status === 'disabled') return assetCard(a)
              const c = check()
              c.setAttribute('aria-label', '选择 ' + a.name)
              c.onchange = () => {
                if (c.checked) selected.add(a)
                else selected.delete(a)
                multi.textContent = '批量修订 (' + selected.size + ')'
              }
              return assetCard(a, c)
            }),
          ),
        )
      }),
    )
  }
  const filters = el(
    'form.filters',
    {
      submit(e) {
        e.preventDefault()
        refresh()
      },
    },
    q,
    category,
    status,
    owner,
    el('button.primary', { type: 'submit' }, icon('search'), '查找'),
  )
  refresh()
  return stack(
    !choose && heading(review ? '审核与发布' : '档案库'),
    review && p('先核对事实、候选素材和画面一致性，再按用途发布。点击档案查看待补项与复核历史。'),
    filters,
    body,
  )
}
async function currentWithdrawal(asset) {
  if (!asset.revisionId) return null
  const latest = list(await api('assets/' + id(asset.assetId) + '/revisions?limit=1'))[0]
  if (latest?.revisionId !== asset.revisionId) {
    throw new Error('档案发布版已变化，请重新打开后核对。')
  }
  return latest.withdrawal
}

export function chooseAsset(callback) {
  const dialog = modal(
    '选择档案',
    library({
      choose: async (a) => {
        const withdrawal = await currentWithdrawal(a)
        if (!dialog.open) return
        // Keep the subject available to editors without reusing a withdrawn publication.
        callback(withdrawal ? { ...a, revisionId: null, withdrawal } : a)
        dialog.close()
      },
    }),
    true,
  )
}

function dateField(value) {
  const d = value && new Date(value)
  return input(d ? new Date(+d - d.getTimezoneOffset() * 60000).toISOString().slice(0, 16) : '', '', {
    type: 'datetime-local',
  })
}
function repeat(container, data, setup) {
  const block = stack()
  const remove = btn('移除', () => block.remove(), 'simple', 'close')
  const state = setup(block, data, remove)
  block.classList.add('nested')
  block.read = state
  container.append(block)
}
function readRows(container) {
  return [...container.children].map((b) => b.read())
}
function claimEditor(block, item, remove) {
  const field = input(item.field, '例如 capacity')
  const value = input(item.value, '原值')
  const unit = input(item.unit, '例如 mL')
  const source = input(item.sourceId, '资料编号')
  const locator = input(item.locator, '第 3 页 / 表格 B2 / 00:10')
  const until = dateField(item.validUntil)
  const verdict = select({ supported: '有依据', disputed: '有争议' }, item.verdict)
  const evidence = stack()
  const choose = (m) => {
    source.value = m.renditionId
    evidence.replaceChildren(
      btn('查看原件', () => preview(m.renditionId)),
      more('抽取文本', el('pre', {}, m.analysis?.text || '没有自动抽取的文字')),
    )
  }
  block.append(
    box('between', bold('事实与出处'), remove),
    grid(
      label('字段', field),
      label('数值或文字', value),
      label('单位', unit),
      label('核对状态', verdict),
      label('原文位置', locator),
      label('失效时间', until),
    ),
    label('资料编号', source),
    row(
      btn('选取资料', () => chooseMedia(choose)),
      btn('导入资料', () => upload(choose)),
    ),
    evidence,
  )
  return () =>
    compact({
      ...item,
      field: required(field, '字段'),
      value:
        String(item.value) === value.value && item.value != null ? item.value : required(value, '值'),
      unit: unit.value.trim(),
      sourceId: required(source, '资料编号'),
      locator: required(locator, '原文位置'),
      validUntil: until.value ? new Date(until.value).toISOString() : null,
      verdict: verdict.value,
    })
}
function attachmentEditor(block, item, remove) {
  const { renditionId, role, ...attrs } = item
  const type = input(role || 'front', 'front / side / creative')
  const details = raw(attrs, 3)
  const move = (n) => {
    if (n < 0 && block.previousElementSibling) block.previousElementSibling.before(block)
    if (n > 0 && block.nextElementSibling) block.nextElementSibling.after(block)
  }
  block.append(
    box(
      'line',
      thumb(renditionId),
      label('用途或机位', type),
      row(
        btn('预览', () => preview(renditionId)),
        btn('上移', () => move(-1)),
        btn('下移', () => move(1)),
        remove,
      ),
    ),
    more('视图参数', p('可填 view、skuId、packId、cameraId、stateId 等字段。'), details),
  )
  return () => ({ ...parse(details), renditionId, role: required(type, '用途或机位') })
}
function memberEditor(block, item, remove) {
  const role = input(item.role, '例：模特 / 商品层')
  const version = input(item.revisionId)
  block.append(
    box('between', bold('固定成员'), remove),
    grid(label('在组内的作用', role), label('版本编号', version)),
    row(
      btn('选择当前已发布版', () =>
        chooseAsset((a) => {
          if (!a.revisionId) throw new Error('此档案尚未发布')
          version.value = a.revisionId
          version.title = a.name
        }),
      ),
    ),
  )
  return () => ({ ...item, revisionId: required(version, '成员版本'), role: required(role, '成员作用') })
}

function editProfile(a, kind, additions) {
  const c = a?.content || {}
  const name = input(a?.name, '输入便于团队查找的名称')
  const owner = input(a?.owner || me.actor)
  const aliases = input(c.aliases?.join(', '), '本地称呼、别名，用逗号分隔')
  const truth = select(
    truths,
    c.truth || (kind === 'character' || kind === 'collection' ? 'fiction' : 'pending'),
  )
  const fields = { ...c.fields }
  const category = kind === 'product' ? select(categories, fields.category) : null
  if (category) delete fields.category
  const entries = Object.entries(profiles[kind]).map(([key, title]) => {
    const node = input(fields[key] ?? '')
    const original = fields[key]
    delete fields[key]
    return { key, title, node, original }
  })
  const extra = raw(fields)
  const translations = raw(c.translations || {})
  const topics = input(c.themes?.join(', '), '科幻、乡村田园、风景名胜、城市地标、地域风土人情')
  const views = input(c.requiredViews?.join(', '), 'front, side, back')
  const claims = stack(),
    media = stack(),
    members = stack()
  for (const record of c.claims || []) repeat(claims, record, claimEditor)
  for (const record of c.members || []) repeat(members, record, memberEditor)
  for (const record of c.media || []) repeat(media, record, attachmentEditor)
  const attach = (m) => {
    const role = m.role && m.role !== 'source' ? m.role : 'front'
    repeat(media, { renditionId: m.renditionId, role }, attachmentEditor)
  }
  for (const m of additions || []) attach(m)
  const save = async () => {
    const values = parse(extra)
    if (category) values.category = category.value
    for (const { node, key, original } of entries) {
      if (node.value.trim())
        values[key] = original != null && String(original) === node.value ? original : node.value.trim()
    }
    const content = compact({
      ...c,
      fields: values,
      aliases: array(aliases.value),
      translations: parse(translations),
      truth: truth.value,
      claims: readRows(claims),
      media: readRows(media),
      members: readRows(members),
      themes: array(topics.value),
      requiredViews: views.value.trim() ? array(views.value) : undefined,
    })
    const payload = { name: required(name, '档案名称'), owner: required(owner, '负责人'), content }
    const result = a
      ? await post('drafts/' + id(a.draftId), payload, { etag: a.etag })
      : await post('assets', { kind, ...payload })
    navigate('asset', { assetId: result.assetId })
    notify('草稿已保存')
  }
  return stack(
    box(
      'editor',
      stack(
        section(
          '档案信息',
          grid(
            label('档案名称', name),
            label('负责人', owner),
            label('资料性质', truth),
            label('别名', aliases),
            category && label('类目模板', category),
            label('主题', topics),
          ),
        ),
        section(
          kinds[kind] + '资料',
          grid(entries.map(({ title, node }) => label(title, node))),
          more(
            '自定义字段与多语言名称',
            label('其他字段', extra),
            label('语言与译文', translations, '示例  {"en":{"name":"Studio"}}'),
          ),
        ),
        section(
          '事实与证据',
          p(
            '保留原文与真实出处。价格、库存、活动需要时效。城市地标需补足 location、direction、capturedAt。',
          ),
          claims,
          btn('添加事实', () => repeat(claims, {}, claimEditor), '', 'add'),
        ),
      ),
      stack(
        section(
          '素材与视角',
          label('必需视角', views, '留空时采用类目建议。手动指定后，缺少任一项会阻断发布。'),
          p('实拍或设定按用途命名。真实档案中的创意图用 concept、creative 或 illustration。'),
          row(
            btn('选取素材', () => chooseMedia(attach)),
            btn('导入文件', () => upload(attach), '', 'upload'),
          ),
          media,
        ),
        section(
          '关联与组合',
          members,
          btn('加入成员', () => repeat(members, {}, memberEditor), '', 'add'),
        ),
      ),
    ),
    box(
      'savebar',
      primary('保存草稿', save),
      a ? p('保存后需重新复核，历史发布版保持不变。') : p('保存后可按缺口发起制作任务。'),
    ),
  )
}

export function newAsset({ kind, media } = {}) {
  if (kind) return stack(heading('新建' + kinds[kind] + '档案'), editProfile(null, kind, media))
  return stack(
    heading('新建档案'),
    p('选择主体类型，保留独立身份、素材与版本。'),
    box(
      'tiles',
      Object.entries(kinds).map(([key, title]) =>
        el(
          'button.tile.kindCard',
          { type: 'button', click: () => navigate('new', { kind: key, media }) },
          box('placeholder.' + key, icon(key)),
          bold(title),
          p(Object.values(profiles[key]).slice(0, 3).join(' · ')),
        ),
      ),
    ),
  )
}

function overview(a) {
  const c = a.content
  const fields = Object.entries(c.fields || {})
  return box(
    'editor',
    stack(
      section(
        '素材与视图',
        c.media?.length
          ? box(
              'tiles',
              c.media.map((item) =>
                el(
                  'button.tile',
                  {
                    type: 'button',
                    click: () => preview(item.renditionId).catch((error) => notify(error.message, true)),
                  },
                  thumb(item.renditionId),
                  bold(faceLabels[item.role] || item.role),
                  p(item.view || item.cameraId || item.role),
                ),
              ),
            )
          : empty('尚未关联素材'),
        can('editor') &&
          btn('定向补齐', () =>
            navigate('studio', {
              assetId: a.assetId,
              brief: '为' + a.name + '补齐' + (a.gaps || []).map((g) => g.key).join('、'),
            }),
          ),
      ),
      section(
        '事实依据',
        c.claims?.length
          ? c.claims.map((claim) =>
              box(
                'nested',
                row(
                  bold(claim.field),
                  claim.value,
                  claim.unit,
                  claim.verdict === 'disputed' ? '存在争议' : '有依据',
                ),
                p(claim.locator),
                claim.validUntil && p('有效至 ' + time(claim.validUntil)),
                btn('核对原件', () => preview(claim.sourceId)),
              ),
            )
          : p('未录入事实。'),
      ),
    ),
    stack(
      section(
        '当前草稿',
        row(badge(a.status), truths[c.truth], a.owner),
        p(time(a.updatedAt)),
        row(
          copy(a.assetId, '主体编号'),
          a.revisionId && copy(a.revisionId, a.withdrawal ? '已撤回版本编号' : '发布版本编号'),
        ),
        gaps(a.gaps) || p('当前未列出资料缺口。'),
        fields.map(([key, value]) => row(p(profiles[a.kind][key] || key), bold(value))),
        json(c, '查看完整数据'),
      ),
      (c.members?.length &&
        section(
          '固定成员',
          c.members.map((m) => row(bold(m.role), copy(m.revisionId))),
        )) ||
        null,
    ),
  )
}

async function review(a) {
  const previous = list(await api('reviews?draftId=' + id(a.draftId)))
  const current = previous.find((r) => r.reviewId === a.reviewId)
  const allowed = purposes()
  const checks = { facts: '事实与出处', media: '素材与主体', consistency: '连续性与一致性' }
  const marks = Object.fromEntries(Object.keys(checks).map((k) => [k, check()]))
  const uses = (current?.purposes?.length ? current.purposes : allowed).map((k) => [k, check()])
  const note = area('', '请写明判断依据，退回需标注具体图片或字段')
  function selected() {
    return uses.filter(([, node]) => node.checked).map(([k]) => k)
  }
  async function submit(decision) {
    const release = decision === 'release'
    const body = { draftId: a.draftId, hash: a.hash, purposes: selected() }
    if (!body.purposes.length && decision !== 'return') throw new Error('请指定本次用途')
    if (release) {
      await post('releases', { ...body, reviewId: a.reviewId, previousRevisionId: a.revisionId })
    } else {
      await post('reviews', {
        ...body,
        decision,
        note: required(note, '判断依据'),
        checks: Object.keys(marks).filter((k) => marks[k].checked),
      })
    }
    navigate('asset', { assetId: a.assetId, tab: 'review' })
    notify(release ? '已发布至资产目录' : '已提交复核记录')
  }
  const reviewed = a.status === 'verified'
  return stack(
    can('reviewer') &&
      !['disabled', 'published'].includes(a.status) &&
      section(
        reviewed ? '发布已核验版本' : '独立复核',
        p('最后编辑人 ' + a.editor + ' · 实际资料须由其他审核人检查。目录发布与公开传播分开管理。'),
        gaps(a.gaps),
        reviewed
          ? json(current, '本次审核记录')
          : row(Object.entries(marks).map(([k, node]) => tick(node, checks[k]))),
        bold('本次用途'),
        row(uses.map(([k, node]) => tick(node, k))),
        !reviewed && label('复核意见', note),
        reviewed
          ? primary('发布到资产目录', () => submit('release'))
          : row(
              primary('复核通过', () => submit('approve')),
              btn('退回修改', () => submit('return'), 'danger'),
            ),
      ),
    section(
      '复核记录',
      previous.length
        ? previous.map((r) =>
            box(
              'nested',
              row(bold(r.reviewer), r.decision === 'approve' ? '通过' : '退回', p(time(r.createdAt))),
              p(r.note),
              p(r.purposes?.join(' · ')),
            ),
          )
        : empty('暂无审核记录。'),
    ),
  )
}

function diff(left, right, base = '') {
  if (JSON.stringify(left) === JSON.stringify(right)) return []
  if (left && right && typeof left === 'object' && typeof right === 'object') {
    return [...new Set([...Object.keys(left), ...Object.keys(right)])].flatMap((k) =>
      diff(left[k], right[k], base ? base + '.' + k : k),
    )
  }
  return [box('diff', code(base), el('del', {}, left ?? '—'), el('ins', {}, right ?? '—'))]
}
function compare(a, r) {
  const clean = (x) => ({ name: x.name, ...x.content })
  const changes = diff(clean(r), clean(a))
  const side = (title, x) =>
    stack(
      bold(title),
      box(
        'tiles',
        (x.content.media || []).map((m) => thumb(m.renditionId)),
      ),
      json(clean(x)),
    )
  modal(
    '版本对照',
    stack(
      grid(side('版本 ' + r.seq, r), side('当前草稿', a)),
      bold('字段变化'),
      changes.length ? changes : empty('两版内容相同。'),
    ),
    true,
  )
}
function withdrawRevision(a, r) {
  const title = r.name + ' · v' + r.seq
  return reason(
    '撤回此版',
    async (reason) => {
      await post('revisions/' + id(r.revisionId) + '/withdraw', { reason })
      navigate('asset', { assetId: a.assetId, tab: 'history' })
      notify(title + ' 已撤回')
    },
    title +
      ' 将停止交付并收回该版的应用访问。历史内容可供核对。如需再次交付，请重新核验并发布新版本。其他版本保持原状。',
  )
}

function history(a) {
  return paged('assets/' + id(a.assetId) + '/revisions', (items) =>
    items.length
      ? stack(
          items.map((r) =>
            section(
              r.name + ' · v' + r.seq,
              row(copy(r.revisionId), p(time(r.createdAt)), r.purposes.join(' · ')),
              r.withdrawal &&
                box(
                  'gaps',
                  row(
                    bold('已撤回'),
                    el('span', {}, r.withdrawal.actor),
                    el('span', {}, time(r.withdrawal.createdAt)),
                  ),
                  el('div', {}, r.withdrawal.reason),
                ),
              row(
                btn('与草稿比较', () => compare(a, r)),
                !r.withdrawal &&
                  a.status !== 'disabled' &&
                  btn('检查用途', () => navigate('supply', { asset: a, revisionId: r.revisionId })),
                btn('使用记录', () => navigate('events', { revisionId: r.revisionId })),
                can('rights') &&
                  !r.withdrawal &&
                  a.status !== 'disabled' &&
                  btn('管理访问', () => navigate('grants', { targetId: r.revisionId })),
                can('rights') &&
                  !r.withdrawal &&
                  btn('撤回此版', () => withdrawRevision(a, r), 'danger'),
                can('editor') &&
                  a.status !== 'disabled' &&
                  btn('复原为草稿', () =>
                    reason(
                      '复原为草稿',
                      async () => {
                        await post('assets/' + id(a.assetId) + '/restore', {
                          revisionId: r.revisionId,
                          etag: a.etag,
                        })
                        navigate('asset', { assetId: a.assetId })
                      },
                      '当前未发布的改动将被替换，历史发布记录仍保留。',
                    ),
                  ),
              ),
            ),
          ),
        )
      : empty('此档案尚未发布。'),
  )
}
export async function asset({ assetId, tab = 'overview', media }) {
  const a = await api('assets/' + id(assetId))
  a.withdrawal = await currentWithdrawal(a)
  const pages = { overview: '资料与缺件' }
  if (can('editor') && a.status !== 'disabled') pages.edit = '编辑草稿'
  pages.review = '审核与发布'
  pages.history = '版本对照'
  return stack(
    heading(
      a.name,
      btn('档案库', () => navigate('library')),
      a.withdrawal && el('span.badge.warn', {}, '最近发布版已撤回'),
      a.revisionId &&
        !a.withdrawal &&
        a.status !== 'disabled' &&
        btn('检查用途', () => navigate('supply', { asset: a })),
      can('rights') &&
        a.status !== 'disabled' &&
        btn(
          '停用',
          () =>
            reason('停用档案', async (reason) => {
              await post('assets/' + id(assetId) + '/disable', { reason })
              navigate('asset', { assetId })
            }),
          'danger',
        ),
    ),
    tabs(pages, pages[tab] ? tab : 'overview', (key) =>
      ({
        overview: () => overview(a),
        edit: () => editProfile(a, a.kind, media),
        review: () => review(a),
        history: () => history(a),
      })[key](),
    ),
  )
}
