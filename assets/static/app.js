import {
  api,
  app,
  area,
  bold,
  box,
  btn,
  can,
  el,
  empty,
  grid,
  heading,
  human,
  icon,
  input,
  kinds,
  label,
  list,
  loading,
  login,
  logout,
  me,
  navigate,
  p,
  primary,
  required,
  roles,
  row,
  run,
  setup,
  stack,
} from './kit.js'
import { asset, assetCard, library, newAsset } from './catalog.js'
import { mediaGrid, mediaPage, ownership, searchPage, upload } from './media.js'
import { job, jobs, jobList, studio } from './production.js'
import { admin, evaluation } from './admin.js'
import { alerts, events, grants, partner, supplements, supply } from './supply.js'

function brand() {
  return box(
    'brand',
    el('img', { src: '/static/mark.svg', alt: '' }),
    bold('WorkLoom'),
    el('span', {}, 'Assets'),
  )
}
function signin() {
  const token = input('', '粘贴工作区访问令牌', {
    type: 'password',
    autocomplete: 'off',
    required: true,
  })
  const submit = el('button.primary', { type: 'submit' }, '进入工作台', icon('next'))
  const error = el('div.problem', { role: 'alert' })
  async function signinAction() {
    error.textContent = ''
    try {
      await login(required(token, '令牌'))
      token.value = ''
      navigate(start())
    } catch (ex) {
      token.value = ''
      error.textContent = ex.message
      token.focus()
    }
  }
  const card = el(
    'form.loginCard',
    {
      autocomplete: 'off',
      submit(e) {
        e.preventDefault()
        run(submit, signinAction)
      },
    },
    brand(),
    stack(el('h1', {}, '登录工作区'), p('使用管理员分配的访问令牌登录。凭据仅在本页内存中保留。')),
    stack(label('访问令牌', token), error, submit),
    p('合作伙伴请使用定向访问凭据，登录后可申请版本与领取交付包。'),
  )
  app.replaceChildren(
    box(
      'welcome',
      box(
        'landscape',
        box(
          'caption',
          el('h2', {}, '数字资产生产与管理平台'),
          el('p', {}, '人物角色 · 商品服务 · 场景空间'),
        ),
      ),
      card,
    ),
  )
}
function hero() {
  const create = can('editor')
  const brief = area(
    '',
    create
      ? '想做一组什么素材？例如，未来农场咖啡站的三机位昼夜空镜'
      : '描述需要的素材或输入型号、地点和机位…',
    2,
  )
  brief.setAttribute('aria-label', create ? '制作需求' : '搜图关键词')
  return box(
    'hero',
    box(
      'composer',
      el('h1', {}, create ? '开始一组新制作' : '查找工作区素材'),
      box(
        'brief',
        brief,
        box(
          'between',
          row(
            btn('专业搜图', () => navigate('search', { text: brief.value }), 'simple', 'search'),
            create &&
              btn(
                '联网找图',
                () => navigate('studio', { operation: 'external-search', brief: brief.value }),
                'simple',
                'media',
              ),
          ),
          create && primary('制定计划', () => navigate('studio', { brief: brief.value }), 'next'),
        ),
      ),
      create &&
        row(
          [
            ['角色定妆', 'character', '制作原创人物的多角度定妆照'],
            ['空间多机位', 'scene', '规划一座虚构的科幻场站，保留门窗与机位关系'],
            ['商品转台', 'turntable', '制作手冲壶概念模型转台'],
            ['分层合成', 'composite', '为海报设计独立底片与前景层'],
          ].map(([label, operation, text]) =>
            btn(label, () => navigate('studio', { operation, brief: brief.value || text }), 'shortcut'),
          ),
        ),
    ),
  )
}
function landing() {
  const recent = stack(loading())
  const gaps = stack(loading())
  const updates = stack(loading())
  const media = stack(loading())
  api('assets?limit=12')
    .then((data) => {
      const assets = list(data)
      const needs = assets.filter((a) => a.gaps?.length)
      recent.replaceChildren(
        heading(
          '近期档案',
          btn('档案库', () => navigate('library'), 'simple', 'next'),
        ),
        assets.length
          ? box(
              'tiles.four',
              assets.slice(0, 4).map((a) => assetCard(a)),
            )
          : can('editor')
            ? box(
                'tiles.four',
                Object.entries(kinds).map(([kind, text]) =>
                  el(
                    'button.tile.kindCard',
                    { type: 'button', click: () => navigate('new', { kind }) },
                    box('placeholder.' + kind, icon(kind)),
                    row(icon('add'), bold(text)),
                  ),
                ),
              )
            : empty('当前还没有档案。'),
      )
      gaps.replaceChildren(
        needs.length
          ? stack(
              needs.slice(0, 4).map((a) =>
                box(
                  'line',
                  stack(bold(a.name), p(a.gaps.map((g) => human(g.key)).join(' · '))),
                  btn('查看缺件', () => navigate('asset', { assetId: a.assetId }), 'simple', 'next'),
                ),
              ),
            )
          : empty('近期档案暂无待补项。'),
      )
    })
    .catch((error) => {
      recent.replaceChildren(empty(error.message))
      gaps.replaceChildren(empty('资料暂时不可用。'))
    })
  api('jobs?limit=4')
    .then((data) => updates.replaceChildren(jobList(list(data))))
    .catch((error) => updates.replaceChildren(empty(error.message)))
  api('media?limit=4')
    .then((data) => {
      media.replaceChildren(
        heading(
          '新入库素材',
          btn('素材库', () => navigate('media'), 'simple', 'next'),
        ),
        mediaGrid(list(data)),
      )
    })
    .catch((error) => media.replaceChildren(empty(error.message)))
  return box(
    'landing',
    hero(),
    recent,
    grid(
      box(
        'panel.stack',
        heading(
          '近期缺件',
          btn('到期提醒', () => navigate('alerts'), 'simple', 'events'),
        ),
        gaps,
      ),
      box(
        'panel.stack',
        heading(
          '制作进度',
          btn('任务记录', () => navigate('jobs'), 'simple', 'next'),
        ),
        updates,
      ),
    ),
    media,
  )
}

const routes = {
  supplements: ['补件申请', supplements],
  home: ['工作台', landing],
  studio: ['制作中心', studio],
  search: ['专业搜图', searchPage],
  jobs: ['任务记录', jobs],
  job: ['任务详情', job],
  media: ['素材库', mediaPage],
  library: ['档案库', library],
  asset: ['档案详情', asset],
  new: ['新建档案', newAsset],
  review: ['审核与发布', () => library({ review: true })],
  supply: ['按用途交付', supply],
  grants: ['应用访问', grants],
  events: ['使用记录', events],
  alerts: ['到期提醒', alerts],
  evaluation: ['专业评测', evaluation],
  admin: ['工作区管理', admin],
  partner: ['伙伴门户', partner],
}
const parent = { new: 'library', asset: 'library', job: 'jobs' }
const start = () => (me.role === 'partner' ? 'partner' : me.role === 'consumer' ? 'supply' : 'home')
function panels() {
  if (!can('editor', 'reviewer', 'rights')) return [['应用', ['partner', 'supply', 'supplements']]]
  return [
    ['制作', ['home', can('editor') && 'studio', 'search', 'jobs']],
    ['资产', ['library', 'media', 'review', 'supply', 'supplements']],
    [
      '管理',
      [
        can('rights') && 'grants',
        'events',
        'alerts',
        can('editor', 'reviewer') && 'evaluation',
        can() && 'admin',
      ],
    ],
  ]
}
function shell(key) {
  const active = parent[key] || key
  const menu = el('nav', { id: 'menu', 'aria-label': '工作台导航' })
  for (const [title, group] of panels()) {
    menu.append(el('small', {}, title))
    for (const name of group.filter(Boolean)) {
      const item = btn(
        routes[name][0],
        () => navigate(name),
        'navItem',
        name === 'partner' ? 'grants' : name,
      )
      if (name === active) item.setAttribute('aria-current', 'page')
      menu.append(item)
    }
  }
  const sidebar = el(
    'aside',
    {},
    brand(),
    menu,
    box(
      'profile',
      box('avatar', me.actor[0].toUpperCase()),
      stack(bold(me.actor), el('small', {}, roles[me.role])),
      btn('退出登录', logout, 'icon', 'logout'),
    ),
  )
  const content = el('main', {}, loading())
  const toggle = btn(
    '展开导航',
    () => {
      sidebar.classList.toggle('open')
      toggle.setAttribute('aria-expanded', String(sidebar.classList.contains('open')))
    },
    'icon',
    'menu',
  )
  toggle.classList.add('toggle')
  toggle.setAttribute('aria-controls', 'menu')
  const header = el(
    'header',
    {},
    row(toggle, el('span.crumb', {}, me.workspace, '  /  '), bold(routes[key][0])),
    row(
      can('editor') &&
        btn(
          '导入资料',
          () => upload(key === 'media' ? () => navigate('media') : null),
          'simple',
          'upload',
        ),
      can('editor') && primary('新建档案', () => navigate('new'), 'add'),
    ),
  )
  const shade = el('button.shade', {
    type: 'button',
    'aria-label': '收起导航',
    click: () => toggle.click(),
  })
  app.replaceChildren(sidebar, shade, box('page', header, content, el('footer', {}, ownership)))
  return content
}
async function route(key, options = {}) {
  window.scrollTo(0, 0)
  if (!me) return signin()
  const main = shell(key)
  document.title = routes[key][0] + ' · WorkLoom Assets'
  try {
    main.replaceChildren(await routes[key][1](options))
  } catch (error) {
    main.replaceChildren(
      empty(error.message),
      btn('重试', () => route(key, options)),
    )
  }
}
setup(route)
document.addEventListener('keydown', (event) => {
  if (
    event.key === 'Escape' &&
    document.querySelector('aside.open') &&
    !document.querySelector('dialog[open]')
  )
    document.querySelector('.toggle')?.click()
})
signin()
