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
  compact,
  copy,
  digest,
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
  list,
  me,
  modal,
  more,
  navigate,
  notify,
  origins,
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
  stack,
  tabs,
  tick,
  time,
  unique,
} from './kit.js'
import { checkedFile, download, filename, preview } from './media.js'
import { chooseAsset } from './catalog.js'

function fromHex(text) {
  if (typeof text !== 'string' || !/^(?:[0-9a-f]{2})+$/i.test(text)) throw new Error('签名或公钥无效')
  return new Uint8Array(text.match(/../g).map((v) => parseInt(v, 16)))
}
async function verifyPackage(bundle) {
  const bytes = Uint8Array.from(atob(bundle.canonical), (c) => c.charCodeAt(0))
  const key = await crypto.subtle.importKey('raw', fromHex(me.publicKey), 'Ed25519', false, ['verify'])
  if (
    bundle.manifestHash !== (await digest(bytes)) ||
    !(await crypto.subtle.verify('Ed25519', key, fromHex(bundle.signature), bytes))
  )
    throw new Error('清单验签失败')
  const manifest = JSON.parse(new TextDecoder().decode(bytes))
  if (
    manifest.packageId !== bundle.packageId ||
    manifest.actor !== me.actor ||
    manifest.consumer !== me.consumer
  ) {
    throw new Error('交付包的编号或接收身份不匹配')
  }
  return manifest
}
function saveBundle(bundle) {
  download(
    new Blob([JSON.stringify(bundle, null, 2)], { type: 'application/json' }),
    bundle.packageId + '.json',
  )
}
async function openBundle(bundle) {
  const manifest = await verifyPackage(bundle)
  const action = area('', '说明本次操作，例如预览商品详情页')
  const use = input(unique())
  const holder = stack()
  const media = manifest.items.flatMap((entry) => entry.candidates)
  const recheck = primary('核验并取件', async () => {
    const decision = await post('packages/' + id(bundle.packageId) + '/authorize', {
      manifestHash: bundle.manifestHash,
      useId: required(use, '使用编号'),
      actionHash: await digest(required(action, '操作说明')),
    })
    if (
      decision.files.length !== media.length ||
      decision.files.some((f, i) => f.renditionId !== media[i].renditionId)
    ) {
      throw new Error('文件顺序或编号与签名包不一致')
    }
    const stage = select({
      preview: '预览',
      download: '下载',
      adopted: '已采纳',
      rejected: '未采纳',
      removed: '已移除',
    })
    const result = area('', '说明结果，系统会将摘要写入使用记录')
    const receipt = stack()
    holder.replaceChildren(
      row(bold('取件有效至 ' + time(decision.expiresAt)), copy(decision.decisionId, '取件决定')),
      ...decision.files.map((f, i) =>
        btn('下载并校验 ' + (i + 1) + ' · ' + media[i].role, async () => {
          const blob = await checkedFile(f.path, media[i].sha256)
          download(blob, filename(media[i]))
          notify('文件摘要匹配，已请求浏览器保存')
        }),
      ),
      label('使用阶段', stage),
      label('结果说明', result),
      btn('回报使用', async () => {
        const data = await post('usages', {
          decisionId: decision.decisionId,
          stage: stage.value,
          resultHash: await digest(required(result, '操作结果')),
        })
        receipt.replaceChildren(bold('使用已记录'), copy(data.usageId))
      }),
      receipt,
    )
  })
  modal(
    '交付包已验签',
    stack(
      row(
        copy(bundle.packageId),
        btn('保存签名包', () => saveBundle({ ...bundle, manifest })),
      ),
      p(
        '当前用途 ' +
          manifest.purpose +
          ' · 项目 ' +
          manifest.contextRef +
          ' · ' +
          media.length +
          ' 份素材',
      ),
      json(manifest, '固定版本、事实与文件顺序'),
      label('使用编号', use),
      label('操作说明', action),
      recheck,
      holder,
    ),
    true,
  )
}
function itemEditor(container, asset, revisionId) {
  const aid = input(asset?.assetId)
  const rid = input(revisionId || asset?.revisionId, '留空取最近发布版本')
  const fields = input('', 'capacity, material')
  const roles = input('', 'front, side')
  const origin = select({ '': '不限', ...origins, web: '联网导入' })
  const aspect = input('', '例如 16:9')
  const must = check(true)
  const extra = raw({})
  const part = box(
    'nested',
    box(
      'between',
      bold(asset?.name || '取用对象'),
      btn('移除', () => part.remove(), 'simple', 'close'),
    ),
    can('editor', 'reviewer', 'rights') &&
      btn('选择档案', () =>
        chooseAsset((a) => {
          aid.value = a.assetId
          rid.value = a.revisionId || ''
        }),
      ),
    grid(
      label('主体编号', aid),
      label('版本编号', rid),
      label('事实字段', fields),
      label('媒体用途与顺序', roles),
      label('素材来源', origin),
      label('画幅', aspect),
    ),
    tick(must, '必须满足'),
    more('附加限制', p('可指定 skuId、packId、lookId、spaceId 等字段。'), extra),
  )
  part.read = (i) => ({
    ...parse(extra),
    ...compact({
      key: 'item' + (i + 1),
      assetId: required(aid, '主体编号'),
      revisionId: rid.value.trim(),
      fields: array(fields.value),
      media: array(roles.value).map((role) =>
        compact({ role, origin: origin.value, aspect: aspect.value.trim() }),
      ),
      required: must.checked,
    }),
  })
  container.append(part)
}
function resolution(data) {
  const ready = data.status !== 'blocked' && data.items.every((x) => !x.required || !x.gaps.length)
  return section(
    '检查结果',
    row(badge(data.status), copy(data.resolveId)),
    gaps(data.gaps),
    data.items.map((item) =>
      box(
        'nested',
        row(bold(item.name || item.key), item.revisionId && copy(item.revisionId)),
        gaps(item.gaps),
        item.claims.map((c) => row(c.field, bold(c.value), c.unit, p(c.locator))),
        item.candidates.map((m) =>
          row(
            bold(m.role),
            m.origin,
            m.mime,
            can('editor', 'reviewer', 'rights') && btn('预览', () => preview(m.renditionId)),
          ),
        ),
        json(item, '查看明细'),
        item.gaps.length && item.assetId
          ? btn('申请补件', () => requestSupplement({ ...data, ...item, role: item.gaps[0].key }))
          : null,
      ),
    ),
    ready
      ? primary('生成交付包', async () =>
          openBundle(await post('packages', { resolveId: data.resolveId })),
        )
      : p('仍有必要项未满足，请补件或调整接收条件。'),
  )
}
export function supply({ asset, revisionId, request } = {}) {
  const use = purpose()
  if (request) use.value = request.purpose
  const context = input(request?.contextRef, '项目或页面编号')
  const channel = input('internal'),
    region = input('internal'),
    provider = input('internal')
  const multiple = check()
  const max = input(20, '', { type: 'number', min: 0, max: 400 })
  const items = stack()
  const caps = raw({})
  const output = stack()
  itemEditor(items, asset || request, revisionId)
  const restore = el('input', { type: 'file', accept: '.json' })
  const run = primary('检查用途', async () => {
    output.replaceChildren()
    if (!items.children.length) throw new Error('请先添加取用对象')
    const body = {
      purpose: use.value,
      contextRef: required(context, '项目编号'),
      channel: channel.value,
      region: region.value,
      provider: provider.value,
      items: Array.from(items.children, (block, index) => block.read(index)),
      capabilities: {
        ...parse(caps),
        multiSubject: multiple.checked,
        maxInputs: Number(required(max, '接收上限')),
      },
    }
    output.replaceChildren(resolution(await post('resolve', body)))
  })
  return stack(
    heading('按用途交付'),
    box(
      'editor',
      stack(
        section(
          '选择事实与素材',
          p('事实字段、媒体用途用逗号分隔。各栏留空即不请求该类内容，两栏都空时仅核对版本与主体。'),
          items,
          btn('增加对象', () => itemEditor(items), '', 'add'),
        ),
      ),
      stack(
        section(
          '交付条件',
          grid(label('使用目的', use), label('项目编号', context)),
          more(
            '渠道与通道能力',
            grid(
              label('渠道', channel),
              label('区域', region),
              label('通道', provider),
              label('接收上限', max),
            ),
            tick(multiple, '接收端已验证支持多类主体同镜'),
            label('额外能力', caps, '可填写 kinds、maxBytes、mime。'),
          ),
          run,
        ),
        output,
        section(
          '重新打开本地签名包',
          p('先核验签名，再按当前访问范围取件。'),
          restore,
          btn('打开并验签', async () => {
            const f = restore.files[0]
            if (!f || f.size > 4 * 1024 * 1024) throw new Error('请选择小于 4 MiB 的签名包')
            await openBundle(JSON.parse(await f.text()))
          }),
        ),
      ),
    ),
  )
}

function revisionNumber(node) {
  const revision = required(node, '已发布版本编号')
  if (!/^rev_[a-f0-9]{24}$/.test(revision)) {
    node.focus()
    throw new Error('请使用已发布的版本编号（rev_ 开头），不接受素材或草稿编号。')
  }
  return revision
}

function allowedKeys(node) {
  const values = array(node.value)
  if ((node.value.trim() && !values.length) || values.includes('*')) {
    node.focus()
    throw new Error('请输入以逗号分隔的具体名称。如需允许全部，请清空该栏。')
  }
  return values
}

function accessScope() {
  const fields = input('', 'capacity, material')
  const roles = input('', 'front, back')
  const until = input('', '', { type: 'datetime-local' })
  return {
    view: stack(
      label('截止时间', until),
      grid(label('可读事实字段', fields), label('可读媒体用途', roles)),
      p(
        '每栏用逗号分隔。可读事实字段留空允许该版本的全部有效事实，可读媒体用途留空允许该版本的全部媒体用途。',
      ),
      p('填写后仅允许列出的名称。同一对象请求的字段和媒体用途须由同一条访问记录覆盖。'),
    ),
    read: () => ({
      fields: allowedKeys(fields),
      roles: allowedKeys(roles),
      until: new Date(required(until, '截止时间')).toISOString(),
    }),
  }
}
function addGrant(targetId) {
  const target = input(targetId?.startsWith('rev_') ? targetId : '', 'rev_ 开头的已发布版本编号')
  const consumer = input('', '接收方应用名')
  const actor = input('', '申请人账号')
  const purposeNode = purpose()
  const context = input('', '项目编号')
  const basis = area('', '访问用途说明')
  const channel = input('*'),
    region = input('*'),
    provider = input('*')
  const scope = accessScope()
  const form = modal(
    '开放应用访问',
    stack(
      p('仅对已发布版本开放应用或伙伴访问。后续发布的新版本需单独开放。'),
      row(
        label('版本编号', target),
        btn('选择当前已发布版', () =>
          chooseAsset((a) => {
            if (!a.revisionId || a.status === 'disabled') throw new Error('请选取已发布且未停用的档案')
            target.value = a.revisionId
          }),
        ),
      ),
      grid(
        label('应用', consumer),
        label('访问人', actor),
        label('用途', purposeNode),
        label('项目编号', context),
      ),
      more(
        '通道条件',
        grid(label('渠道', channel), label('区域', region), label('提供方', provider)),
        p('渠道、区域、提供方分别留空或填写 * 表示不限。访问人或项目编号填写 * 也表示不限该项。'),
      ),
      scope.view,
      label('备注', basis),
      primary('开放访问', async () => {
        await post('grants', {
          targetId: revisionNumber(target),
          consumer: required(consumer, '应用名'),
          actor: required(actor, '访问人'),
          contextRef: required(context, '项目编号'),
          purpose: purposeNode.value,
          basis: basis.value.trim(),
          channel: channel.value,
          region: region.value,
          provider: provider.value,
          ...scope.read(),
        })
        form.close()
        navigate('grants')
      }),
    ),
    true,
  )
}
function handleRequest(r) {
  const fields = accessScope()
  const note = area()
  async function decision(value) {
    await post('requests/' + id(r.requestId) + '/decide', {
      decision: value,
      note: required(note, '处理意见'),
      ...(value === 'approve' ? fields.read() : {}),
    })
    dialog.close()
    navigate('grants', { tab: 'requests' })
  }
  const dialog = modal(
    '处理合作申请',
    stack(
      bold(r.actor + ' · ' + r.consumer),
      p(r.note),
      p('项目 ' + r.contextRef + ' · 用途 ' + r.purpose),
      copy(r.revisionId),
      fields.view,
      label('处理意见', note),
      row(
        primary('同意申请', () => decision('approve')),
        btn('拒绝申请', () => decision('deny'), 'danger'),
      ),
    ),
  )
}
function requests() {
  return paged('requests', (items) =>
    items.length
      ? stack(
          items.map((r) =>
            section(
              r.contextRef + ' · ' + r.purpose,
              row(
                badge({ approve: 'approved', deny: 'denied' }[r.status] || r.status),
                r.actor + ' / ' + r.consumer,
                copy(r.revisionId),
                p(time(r.createdAt)),
              ),
              p(r.note),
              r.response && p(r.response),
              can('rights') && r.status === 'pending' && btn('处理申请', () => handleRequest(r)),
              r.status === 'approve' &&
                row(
                  p('有效至 ' + time(r.until)),
                  btn('取用此版本', () => navigate('supply', { request: r, revisionId: r.revisionId })),
                ),
            ),
          ),
        )
      : empty('还没有合作申请。'),
  )
}
export function partner() {
  const revision = input('', '由合作方提供')
  const use = purpose()
  const project = input()
  const note = area()
  return stack(
    heading('合作伙伴门户'),
    box(
      'editor',
      section(
        '申请版本访问',
        p('请填写 rev_ 开头的已发布版本编号。工作区管理人按项目和用途开通。'),
        label('版本编号', revision),
        label('使用目的', use),
        label('项目编号', project),
        label('用途说明', note),
        primary('提交申请', async () => {
          if (project.value.trim() === '*') throw new Error('申请访问需要具体的项目编号')
          await post('requests', {
            revisionId: revisionNumber(revision),
            purpose: use.value,
            contextRef: required(project, '项目编号'),
            note: required(note, '用途说明'),
          })
          navigate('partner')
          notify('已提交申请')
        }),
      ),
      stack(
        heading(
          '我的申请',
          btn('刷新', () => navigate('partner'), '', 'refresh'),
        ),
        requests(),
      ),
    ),
  )
}
export function grants({ targetId = '', tab = 'access' } = {}) {
  return stack(
    heading(
      '应用访问',
      primary('开放访问', () => addGrant(targetId), 'add'),
    ),
    tabs({ access: '开放记录', requests: '合作申请', alerts: '到期提醒' }, tab, (key) => {
      if (key === 'requests') return requests()
      if (key === 'alerts') return alerts()
      return paged(targetId ? 'grants?targetId=' + id(targetId) : 'grants', (items) =>
        items.length
          ? stack(
              items.map((g) =>
                section(
                  g.consumer + ' · ' + g.purpose,
                  row(
                    badge(
                      g.status === 'active' && Date.parse(g.until) < Date.now() ? 'expired' : g.status,
                    ),
                    copy(g.targetId),
                    p('截止 ' + time(g.until)),
                  ),
                  p(g.basis),
                  json(g, '访问范围'),
                  row(
                    btn('引用反查', () => navigate('events', { grantId: g.grantId })),
                    g.status === 'active' &&
                      btn(
                        '收回',
                        () =>
                          reason('收回访问', async (reason) => {
                            await post('grants/' + id(g.grantId) + '/revoke', { reason })
                            navigate('grants')
                          }),
                        'danger',
                      ),
                  ),
                ),
              ),
            )
          : empty('当前范围没有访问记录。'),
      )
    }),
  )
}
export async function alerts() {
  const records = list(await api('alerts'))
  return section(
    '已到期及未来 14 天',
    records.length
      ? records.map((a) =>
          box(
            'line',
            badge(a.code === 'EXPIRED' ? 'expired' : 'pending'),
            bold(a.key),
            p(time(a.until)),
            copy(a.targetId),
            a.targetId.startsWith('asset_')
              ? btn('查看档案', () => navigate('asset', { assetId: a.targetId }))
              : can('rights') && btn('查看范围', () => navigate('grants', { targetId: a.targetId })),
          ),
        )
      : empty('暂时没有提醒。'),
  )
}
export function events({ revisionId, grantId } = {}) {
  const field = select(
    { revisionId: '发布版本', grantId: '访问记录', renditionId: '单份素材' },
    grantId ? 'grantId' : 'revisionId',
  )
  const target = input(revisionId || grantId)
  const content = stack()
  const lookup = primary('查询引用', async () => {
    const items = list(
      await api('impacts?' + new URLSearchParams({ [field.value]: required(target, '目标编号') })),
    )
    content.replaceChildren(
      items.length
        ? stack(
            items.map((r) =>
              box(
                'line',
                bold(r.kind),
                copy(r.id),
                r.contextRef,
                r.consumer,
                r.stage,
                p(time(r.createdAt)),
              ),
            ),
          )
        : empty('暂无引用记录。'),
    )
  })
  if (target.value) lookup.click()
  return stack(
    heading('使用记录'),
    section('反查变更影响', row(field, target, lookup), content),
    section(
      '变更事件',
      paged('events', (items) =>
        items.length
          ? stack(
              items.map((e) =>
                box(
                  'nested',
                  row(bold('#' + e.eventId), e.actor, e.action, p(time(e.recorded))),
                  json(e, '事件内容'),
                ),
              ),
            )
          : empty('已到最新记录。'),
      ),
    ),
  )
}

function requestSupplement(data = {}) {
  const asset = input(data.assetId)
  const revision = input(data.revisionId)
  const role = input(data.role || 'general')
  const context = input(data.contextRef)
  const use = purpose()
  if (data.purpose) use.value = data.purpose
  const budget = input()
  const note = area('', '请说明缺少的内容、机位和验收要求')
  const form = modal(
    '提交补件申请',
    stack(
      p('提交后由工作区制作团队处理，不会自动创建制作任务。'),
      grid(
        label('主体编号', asset),
        label('版本编号（可选）', revision),
        label('用途', use),
        label('项目编号', context),
        label('缺少的素材用途', role),
        label('预算编号（可选）', budget),
      ),
      label('补件要求', note),
      primary('提交补件', async () => {
        await post(
          'supplements',
          compact({
            assetId: required(asset, '主体编号'),
            revisionId: revision.value.trim(),
            contextRef: required(context, '项目编号'),
            role: required(role, '素材用途'),
            purpose: use.value,
            budgetRef: budget.value.trim(),
            note: required(note, '补件要求'),
          }),
        )
        form.close()
        navigate('supplements')
      }),
    ),
  )
}
function replySupplement(item) {
  const revision = input()
  const note = area('', '说明处理结果和后续建议')
  const form = modal(
    '答复补件',
    stack(
      p(item.note),
      label(
        '可取用版本（可选）',
        revision,
        '仅可推荐同一主体、同一用途的已发布版本。对方取件时仍需核验。',
      ),
      label('答复内容', note),
      primary('提交答复', async () => {
        await post(
          'supplements/' + id(item.supplementId) + '/reply',
          compact({ revisionId: revision.value.trim(), note: required(note, '答复内容') }),
        )
        form.close()
        navigate('supplements')
      }),
    ),
  )
}
export function supplements() {
  return stack(
    heading(
      '补件申请',
      btn('刷新', () => navigate('supplements'), '', 'refresh'),
      primary('申请补件', () => requestSupplement(), 'add'),
    ),
    paged('supplements', (items) =>
      items.length
        ? stack(
            items.map((item) =>
              section(
                item.contextRef + ' · ' + human(item.role),
                row(
                  copy(item.assetId, '主体编号'),
                  item.revisionId && copy(item.revisionId, '版本编号'),
                  p(item.actor + ' / ' + item.purpose + ' · ' + time(item.createdAt)),
                ),
                p(item.note),
                item.budgetRef && copy(item.budgetRef, '预算编号'),
                row(
                  can('editor') &&
                    btn('定向制作', () =>
                      navigate('studio', { assetId: item.assetId, brief: item.note }),
                    ),
                  can('editor') && btn('答复补件', () => replySupplement(item)),
                ),
                item.responses.length
                  ? item.responses.map((r) =>
                      box(
                        'nested',
                        row(bold(r.actor), p(time(r.createdAt))),
                        p(r.note),
                        r.revisionId &&
                          row(
                            copy(r.revisionId),
                            btn('核对版本', () =>
                              navigate('supply', { request: item, revisionId: r.revisionId }),
                            ),
                          ),
                      ),
                    )
                  : p('待答复'),
              ),
            ),
          )
        : empty('暂无补件申请。'),
    ),
  )
}
