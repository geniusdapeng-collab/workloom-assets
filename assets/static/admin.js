import {
  api,
  area,
  array,
  badge,
  bold,
  box,
  btn,
  check,
  code,
  compact,
  copy,
  el,
  empty,
  grid,
  heading,
  id,
  input,
  json,
  label,
  list,
  me,
  modal,
  navigate,
  notify,
  p,
  paged,
  post,
  primary,
  reason,
  required,
  roles,
  row,
  section,
  select,
  stack,
  tabs,
  tick,
  time,
  unique,
} from './kit.js'

function provision() {
  const actor = input('', '唯一的登录名')
  const role = select(roles, 'editor')
  const consumer = input('', '例如 studio 或 catalog')
  const purposes = input('preview', '多个用途用逗号分隔')
  const expiry = input('', '', { type: 'datetime-local' })
  // Keep this value only for the lifetime of this modal and retain it on a transport error.
  const token = unique().replaceAll('-', '') + unique().replaceAll('-', '')
  const dialog = modal(
    '创建身份',
    stack(
      grid(
        label('登录名', actor),
        label('身份类型', role),
        label('接入应用', consumer),
        label('有效至', expiry),
      ),
      label('可用目的', purposes, '可按需填写 preview、edit.reference、catalog.internal-preview。'),
      p('制作、复核和访问管理身份属于工作区，可浏览内部资料。外部接入请选择接入应用或合作伙伴。'),
      primary('创建身份', async () => {
        const principal = await post(
          'identities',
          compact({
            actor: required(actor, '登录名'),
            consumer: required(consumer, '接入应用'),
            role: role.value,
            purposes: array(required(purposes, '用途')),
            token,
            expiresAt: expiry.value ? new Date(expiry.value).toISOString() : undefined,
          }),
        )
        dialog.close()
        navigate('admin')
        const secret = modal(
          '已创建 ' + principal.actor,
          stack(
            p('凭据仅在此显示一次，关闭前请安全保存，勿发到公开渠道。'),
            el('textarea.raw', { readOnly: true, rows: 3, value: token }),
            btn('复制访问令牌', async () => {
              await navigator.clipboard.writeText(token)
              notify('已复制')
            }),
            btn('已保存', () => secret.close()),
          ),
        )
      }),
    ),
  )
}
async function identities() {
  const rows = list(await api('identities'))
  return stack(
    row(primary('创建身份', provision, 'add')),
    section(
      '工作区成员与应用',
      rows.map((r) =>
        box(
          'line',
          stack(bold(r.actor + ' · ' + roles[r.role]), p(r.consumer + ' / ' + r.purposes.join(' · '))),
          badge(
            !r.enabled
              ? 'disabled'
              : r.expiresAt && Date.parse(r.expiresAt) < Date.now()
                ? 'expired'
                : 'active',
          ),
          r.expiresAt && p(time(r.expiresAt)),
          r.actor !== me.actor &&
            r.enabled &&
            btn(
              '停用',
              () =>
                reason('停用身份', async (reason) => {
                  await post('identities/' + id(r.id) + '/disable', { reason })
                  navigate('admin')
                }),
              'danger',
            ),
        ),
      ),
    ),
  )
}
function budgets() {
  const title = input()
  const cap = input(0, '', { type: 'number', min: 0, max: 1000000000, step: 1 })
  return stack(
    section(
      '新增制作账本',
      p('按人民币分计。创建账本不会发起采购或充值。'),
      grid(label('账本名称', title), label('费用上限（分）', cap)),
      primary('建立账本', async () => {
        await post('budgets', {
          currency: 'CNY',
          label: required(title, '账本名称'),
          capMinor: Number(required(cap, '上限')),
        })
        navigate('admin', { tab: 'budgets' })
      }),
    ),
    paged('budgets', (items) =>
      items.length
        ? stack(
            items.map((b) =>
              section(
                b.label,
                row(
                  copy(b.budgetRef),
                  b.currency,
                  p(
                    '上限 ' +
                      b.capMinor +
                      ' · 已用 ' +
                      b.spentMinor +
                      ' · 预占 ' +
                      b.reservedMinor +
                      '（最小货币单位）',
                  ),
                ),
              ),
            ),
          )
        : empty('还没有制作账本。'),
    ),
  )
}
async function indexes() {
  const state = await api('index')
  const target = select(
    { 'balanced-v1': '综合视觉', 'detail-v1': '局部细节' },
    state.staging || (state.active === 'balanced-v1' ? 'detail-v1' : 'balanced-v1'),
  )
  const cap = input(250, '', { type: 'number', min: 1, max: 1000, step: 1 })
  function refresh() {
    navigate('admin', { tab: 'indexes' })
  }
  function change(action, destination) {
    const title = action === 'rollback' ? '回滚索引' : '切换索引'
    const dialog = modal(
      title,
      stack(
        p('将当前工作区从 ' + state.active + ' 切换至 ' + destination + '。操作仅影响检索排序。'),
        primary('确认' + title, async () => {
          await post('index', { action, target: destination, epoch: state.epoch })
          dialog.close()
          refresh()
          notify('当前索引已切换至 ' + destination)
        }),
      ),
    )
  }
  return stack(
    section(
      '检索索引状态',
      row(bold(state.active), code(state.storage), p(state.dimensions + ' 维 · 版本 ' + state.epoch)),
      p('特征提取器 ' + state.encoder),
      p('待切换 ' + (state.staging || '无') + ' · 可回滚 ' + (state.previous || '无')),
      Object.entries(state.counts).map(([name, count]) => row(code(name), count + ' 张')),
      row(
        btn('更新状态', refresh, '', 'refresh'),
        state.staging && primary('切换索引', () => change('activate', state.staging)),
        state.previous && btn('回滚索引', () => change('rollback', state.previous)),
      ),
    ),
    section(
      '批量构建',
      p('每次仅补齐一个批次。候选索引完整后方可切换，生效前仍使用当前索引。'),
      grid(label('目标索引', target), label('单批上限', cap)),
      primary('构建下一批', async () => {
        const data = await post('index', {
          action: 'build',
          target: target.value,
          limit: Number(required(cap, '单批上限')),
        })
        refresh()
        notify(
          '已写入 ' +
            data.inserted +
            ' 张。' +
            (data.complete ? '构建完毕。' : '仍有未索引素材，请继续下一批。'),
        )
      }),
    ),
  )
}
export function admin({ tab = 'identities' } = {}) {
  return stack(
    heading('工作区管理'),
    tabs(
      { identities: '身份管理', budgets: '预算与费用', capabilities: '模型与能力', indexes: '检索索引' },
      tab,
      async (key) => {
        if (key === 'identities') return identities()
        if (key === 'budgets') return budgets()
        if (key === 'indexes') return indexes()
        const data = await api('capabilities')
        return stack(
          section(
            '制作服务',
            p('服务配置由本机运维管理。'),
            json(data.rates, '工序费率'),
            Object.entries(data.operations).map(([k, v]) =>
              box(
                'line',
                bold(v.title),
                code(k),
                p(v.description),
                v.configured === false
                  ? badge('disabled')
                  : btn('选用', () => navigate('studio', { operation: k })),
              ),
            ),
          ),
          section('方法版本', code(data.version), json(data.themes, '领域知识卡')),
        )
      },
    ),
  )
}
async function newEvaluation() {
  const cases = list(await api('cases'))
  const choices = cases.map((x) => ({ item: x, mark: check() }))
  const dialog = modal(
    '新建对照评测',
    stack(
      p('为每个样例运行三组同条件流程，按匿名顺序复核方案。'),
      row(
        btn('全选', () =>
          choices.forEach((x) => {
            x.mark.checked = true
          }),
        ),
        btn('清空', () =>
          choices.forEach((x) => {
            x.mark.checked = false
          }),
        ),
      ),
      box(
        'scroll',
        choices.map(({ item, mark }) => tick(mark, item.id + ' · ' + item.brief)),
      ),
      primary('开始评测', async () => {
        const ids = choices.filter((x) => x.mark.checked).map((x) => x.item.id)
        if (!ids.length) throw new Error('请至少选择一份样例')
        const data = await post('evaluations', { cases: ids })
        dialog.close()
        navigate('evaluation', { evaluationId: data.evaluationId })
      }),
    ),
    true,
  )
}
function ballot(entry, key) {
  const note = area('', '写明关键缺陷或可采纳理由')
  const passed = select({ '': '请选择', yes: '通过', no: '退回' })
  const minutes = input(0, '', { type: 'number', min: 0, step: 1 })
  return section(
    entry.brief || entry.id,
    p(entry.criterion),
    el('pre', {}, JSON.stringify(entry.output, null, 2)),
    grid(label('结论', passed), label('返工分钟', minutes)),
    label('复核意见', note),
    btn('提交判断', async () => {
      await post('evaluations/' + id(key) + '/vote', {
        ballotId: entry.id,
        passed: required(passed, '结论') === 'yes',
        note: required(note, '复核意见'),
        minutes: Number(required(minutes, '分钟数')),
      })
      navigate('evaluation', { evaluationId: key })
    }),
  )
}
export async function evaluation({ evaluationId } = {}) {
  if (evaluationId) {
    const data = await api('evaluations/' + id(evaluationId))
    return stack(
      heading(
        '盲评与裁决',
        btn('返回列表', () => navigate('evaluation')),
      ),
      section(
        '评测结果',
        copy(evaluationId),
        p(
          data.status === 'completed'
            ? '已结案，两人独立判断，意见不一致时由第三人裁决。'
            : '当前待你判断 ' + data.ballots.length + ' 项。各组结果将在独立评审结束后公布。',
        ),
        json(data.metrics, '分组指标'),
      ),
      (data.ballots || []).map((x) => ballot(x, evaluationId)),
    )
  }
  return stack(
    heading('专业评测', primary('新建评测', newEvaluation, 'add')),
    p('固定题目与输入，分别比较通用流程、专业方法和领域协作。'),
    paged('evaluations', (items) =>
      items.length
        ? stack(
            items.map((i) =>
              section(
                time(i.createdAt),
                row(
                  copy(i.evaluationId),
                  btn('进入评测', () => navigate('evaluation', { evaluationId: i.evaluationId })),
                ),
              ),
            ),
          )
        : empty('尚未开展对照评测。'),
    ),
  )
}
