"""Opt-in Chrome journeys using the real HTTP/DB stack. No network providers are called."""

import os
from datetime import datetime, timedelta
from hashlib import sha256
from pathlib import Path

import pytest
from playwright.sync_api import expect, sync_playwright

from assets import worker
from assets.seed import demo
from assets.server import app


@pytest.fixture(scope="session")
def chrome():
    expect.set_options(timeout=15_000)
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(
            channel=os.environ.get("ASSETS_TEST_BROWSER", "chrome")
        )
        try:
            yield browser
        finally:
            browser.close()


@pytest.fixture
def screen(chrome, api):
    context = chrome.new_context(viewport={"width": 1440, "height": 900})
    errors = []
    page = context.new_page()
    page.set_default_timeout(20_000)
    page.on("pageerror", lambda error: errors.append(error.message))
    page.on("response", lambda r: errors.append((r.status, r.url)) if r.status >= 500 else None)
    page.goto(str(api.http.base_url))
    try:
        yield page
    finally:
        context.close()
        assert not errors


def capture(page, name):
    folder = os.environ.get("ASSETS_UI_SHOTS")
    if folder:
        path = Path(folder)
        path.mkdir(parents=True, exist_ok=True)
        expect(page.locator("main .empty .spinner")).to_have_count(0)
        if name.startswith("home-"):
            page.evaluate("window.scrollTo(0,document.body.scrollHeight)")
            expect(page.locator(".landing .thumb img")).to_have_count(8)
            page.evaluate("window.scrollTo(0,0)")
        elif name.startswith("档案库-"):
            expect(page.locator("main .thumb img")).to_have_count(4)
        elif name in {"search", "job", "search-crop"}:
            expect(page.locator("main .thumb img").first).to_be_visible()
        page.evaluate("window.scrollTo(0,0)")
        page.wait_for_function("""() => ![...document.querySelectorAll('.thumb .spinner')]
            .some(n => n.getBoundingClientRect().top < innerHeight)""")
        page.evaluate("Promise.all(Array.from(document.images, image => image.decode()))")
        page.screenshot(path=path / (name + ".png"), full_page=False)


def login(page, api):
    page.get_by_label("访问令牌").fill(api.token)
    click(page, "进入工作台")
    expect(page.locator("main")).to_be_visible()


def click(scope, name):
    scope.get_by_role("button", name=name, exact=True).click()


def nav(page, name):
    if page.viewport_size["width"] <= 980:
        click(page, "展开导航")
    click(page.locator("nav"), name)
    expect(page.locator("header strong")).to_have_text(name)


def field(scope, title):
    return scope.get_by_label(title, exact=True)


def idle(page):
    expect(page.locator("main .empty .spinner")).to_have_count(0)
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    expect(page.locator(".toast.error")).to_have_count(0)


def run_one(api):
    info = api.call("me")
    assert worker.tick(app.state.pool, info["tenant"], info["workspace"])


def create_asset(api):
    a = api.call("assets", {"kind": "character", "name": "岚", "content": {"truth": "fiction"}})
    review = api.call(
        "reviews",
        {
            "draftId": a["draftId"],
            "hash": a["hash"],
            "note": "原创",
            "decision": "approve",
            "purposes": ["preview"],
            "checks": ["facts", "consistency", "media"],
        },
    )
    return api.call(
        "releases",
        {
            "draftId": a["draftId"],
            "hash": a["hash"],
            "previousRevisionId": None,
            "reviewId": review["reviewId"],
            "purposes": ["preview"],
        },
    )


def test_sizes_and_routes(api, screen):
    demo(api.token)
    for width, height in [(1440, 900), (390, 844)]:
        screen.set_viewport_size({"width": width, "height": height})
        screen.reload()
        capture(screen, f"login-{width}")
        login(screen, api)
        expect(screen.locator(".four img").first).to_be_visible()
        idle(screen)
        if width == 1440:
            assert screen.locator("nav").evaluate("menu => menu.scrollHeight <= menu.clientHeight")
        capture(screen, f"home-{width}")
        for name in (
            "制作中心",
            "专业搜图",
            "任务记录",
            "档案库",
            "素材库",
            "审核与发布",
            "按用途交付",
            "补件申请",
            "应用访问",
            "使用记录",
            "到期提醒",
            "专业评测",
            "工作区管理",
        ):
            nav(screen, name)
            idle(screen)
            expect(screen.locator("main")).not_to_contain_text("Not Found")
            if name == "专业搜图" and width == 1440:
                field(screen, "文字描述").fill("手冲壶")
                click(screen, "查找素材")
                expect(screen.locator("main")).to_contain_text("匹配度")
                capture(screen, "search")
            if name in ("制作中心", "档案库", "按用途交付"):
                capture(screen, f"{name}-{width}")
        click(screen, "检索索引")
        expect(screen.locator("main")).to_contain_text("检索索引状态")
        idle(screen)


def test_invalid_login_and_empty_state(api, screen):
    field(screen, "访问令牌").fill("invalid-test-token")
    click(screen, "进入工作台")
    expect(screen.get_by_role("alert")).to_be_visible()
    expect(field(screen, "访问令牌")).to_have_value("")
    login(screen, api)
    nav(screen, "档案库")
    expect(screen.locator("main")).to_contain_text("没有档案")
    click(screen, "新建档案")
    screen.get_by_text("人物角色", exact=True).click()
    click(screen, "保存草稿")
    expect(screen.locator(".toast.error")).to_contain_text("档案名称")
    click(screen, "退出登录")
    expect(field(screen, "访问令牌")).to_be_visible()
    assert not api.call("assets")["items"]


def test_upload_search_crop_and_profile(api, screen):
    from io import BytesIO

    from PIL import Image

    source = BytesIO()
    Image.new("RGB", (160, 160), "#295948").save(source, format="PNG")
    login(screen, api)
    click(screen, "导入资料")
    dialog = screen.get_by_role("dialog")
    dialog.locator('input[type="file"]').set_input_files(
        {"name": "绿叶.png", "mimeType": "image/png", "buffer": source.getvalue()}
    )
    click(dialog, "导入所选文件")
    expect(dialog).to_contain_text("已导入")
    click(dialog, "完成")
    nav(screen, "专业搜图")
    click(screen, "选择参考图")
    click(dialog, "选用")
    canvas = screen.locator("canvas.crop")
    expect(canvas).to_be_visible()
    box = canvas.bounding_box()
    screen.mouse.move(box["x"] + 10, box["y"] + 10)
    screen.mouse.down()
    screen.mouse.move(box["x"] + 110, box["y"] + 110)
    screen.mouse.up()
    click(screen, "查找素材")
    expect(screen.locator("main")).to_contain_text("匹配度")
    capture(screen, "search-crop")
    click(screen, "新建档案")
    screen.get_by_text("商品与服务", exact=True).click()
    name = "<新品> 春 & 夏"
    field(screen, "档案名称").fill(name)
    field(screen, "资料性质").select_option("verified")
    field(screen, "SKU").fill("T12")
    click(screen, "选取素材")
    click(dialog, "选用")
    click(screen, "添加事实")
    field(screen, "字段").fill("capacity")
    field(screen, "数值或文字").fill("350")
    field(screen, "单位").fill("mL")
    field(screen, "原文位置").fill("标签")
    click(screen, "选取资料")
    click(dialog, "选用")
    click(screen, "保存草稿")
    expect(screen.get_by_role("heading", name=name)).to_be_visible()
    expect(screen.locator("main")).to_contain_text("350")
    click(screen, "编辑草稿")
    field(screen, "包装版").fill("V2")
    click(screen, "保存草稿")
    expect(screen.locator("main")).to_contain_text("V2")
    nav(screen, "档案库")
    screen.locator("main input[type=checkbox]").check()
    click(screen, "批量修订")
    field(dialog, "分配给").fill("editor2")
    click(dialog, "保存批量修订")
    expect(dialog).to_have_count(0)
    assert api.call("assets")["items"][0]["owner"] == "editor2"


def test_job_to_signed_bundle(api, screen):
    login(screen, api)
    nav(screen, "制作中心")
    op = field(screen, "工序选择")
    for item in api.call("capabilities")["operations"]:
        op.select_option(item)
        idle(screen)
    op.select_option("pose")
    expect(screen.locator("canvas.pose")).to_be_visible()
    screen.locator("input[type=range]").first.press("ArrowLeft")
    click(screen, "加入清单")
    op.select_option("model3d")
    click(screen, "加入清单")
    capture(screen, "studio")
    click(screen, "生成计划")
    click(screen, "提交选中项")
    expect(screen.locator("main")).to_contain_text("排队中")
    run_one(api)
    run_one(api)
    click(screen, "刷新")
    expect(screen.locator(".badge").first).to_have_text("已完成")
    capture(screen, "job")
    dialog = screen.get_by_role("dialog")
    screen.locator("main .preview").last.click()
    expect(dialog.locator("canvas.model")).to_be_visible()
    dialog.locator("input[type=range]").first.press("ArrowRight")
    capture(screen, "model")
    click(dialog, "关闭")
    screen.get_by_label("加入所选").first.check()
    click(screen, "用所选新建档案")
    screen.get_by_text("人物角色", exact=True).click()
    field(screen, "档案名称").fill("阿蓝")
    field(screen, "用途或机位").fill("front")
    click(screen, "保存草稿")
    click(screen.locator("main"), "审核与发布")
    for value in ("事实与出处", "素材与主体", "连续性与一致性", "preview"):
        field(screen, value).check()
    field(screen, "复核意见").fill("原创形象")
    click(screen, "复核通过")
    expect(screen.locator("main")).to_contain_text("发布已核验版本")
    field(screen, "preview").check()
    click(screen, "发布到资产目录")
    expect(
        screen.locator("main").get_by_role("button", name="检查用途", exact=True)
    ).to_be_visible()
    click(screen, "版本对照")
    click(screen, "与草稿比较")
    expect(dialog).to_contain_text("两版内容相同")
    click(dialog, "关闭")
    screen.locator("main").get_by_role("button", name="检查用途").first.click()
    field(screen, "项目编号").fill("p001")
    field(screen, "媒体用途与顺序").fill("front")
    click(screen, "检查用途")
    click(screen, "生成交付包")
    expect(dialog).to_contain_text("交付包已验签")
    field(dialog, "操作说明").fill("内部审阅")
    click(dialog, "核验并取件")
    with screen.expect_download() as result:
        click(dialog, "下载并校验 1 · front")
    item = api.call("media")["items"][-1]
    assert sha256(result.value.path().read_bytes()).hexdigest() == item["sha256"]
    field(dialog, "结果说明").fill("已查阅")
    click(dialog, "回报使用")
    expect(dialog).to_contain_text("使用已记录")


def test_partner_inbox_and_revoke(api, screen):
    version = create_asset(api)
    partner = api.user("partner", consumer="docs")
    login(screen, partner)
    expect(screen.locator("nav")).not_to_contain_text("档案库")
    field(screen, "版本编号").fill(version["revisionId"])
    field(screen, "项目编号").fill("p")
    field(screen, "用途说明").fill("查阅资料")
    click(screen, "提交申请")
    expect(screen.locator("main")).to_contain_text("待处理")
    capture(screen, "partner")
    click(screen, "退出登录")
    login(screen, api)
    nav(screen, "应用访问")
    click(screen, "合作申请")
    click(screen, "处理申请")
    field(screen, "截止时间").fill(
        (datetime.now() + timedelta(days=3)).isoformat(timespec="minutes")
    )
    field(screen, "处理意见").fill("只读")
    click(screen, "同意申请")
    expect(screen.locator("main")).to_contain_text("已通过")
    grant = api.call("grants")["items"][0]
    assert grant["fields"] == [] and grant["roles"] == []
    click(screen, "退出登录")
    login(screen, partner)
    click(screen, "取用此版本")
    click(screen, "检查用途")
    expect(screen.locator("main .badge")).to_have_text("可用")
    click(screen, "退出登录")
    login(screen, api)
    nav(screen, "应用访问")
    click(screen, "收回")
    field(screen, "操作依据").fill("项目结束")
    click(screen.get_by_role("dialog"), "收回访问")
    expect(screen.locator("main .badge")).to_have_text("已撤销")
    click(screen, "退出登录")
    login(screen, partner)
    click(screen, "取用此版本")
    click(screen, "检查用途")
    expect(screen.locator("main .badge")).to_have_text("已阻断")


def test_grant_published_revision_only(api, screen):
    version = create_asset(api)
    recipient = api.user("consumer", consumer="catalog")
    login(screen, api.user("rights"))
    nav(screen, "应用访问")
    click(screen, "开放访问")
    dialog = screen.get_by_role("dialog", name="开放应用访问")
    field(dialog, "版本编号").fill("media_" + "0" * 24)
    click(dialog, "开放访问")
    expect(dialog.locator(".toast.error")).to_contain_text("不接受素材或草稿编号")
    click(dialog, "关闭提示")
    assert not api.call("grants")["items"]

    click(dialog, "选择当前已发布版")
    click(screen.get_by_role("dialog", name="选择档案"), "选择")
    expect(field(dialog, "版本编号")).to_have_value(version["revisionId"])
    field(dialog, "应用").fill("catalog")
    field(dialog, "访问人").fill(recipient.call("me")["actor"])
    field(dialog, "项目编号").fill("catalog-a")
    field(dialog, "截止时间").fill(
        (datetime.now() + timedelta(days=1)).isoformat(timespec="minutes")
    )
    field(dialog, "可读事实字段").fill("brand，capacity")
    field(dialog, "可读媒体用途").fill("front, side")
    click(dialog, "开放访问")
    expect(screen.locator("main .badge")).to_have_text("生效中")
    grant = api.call("grants")["items"][0]
    assert grant["targetId"] == version["revisionId"]
    assert grant["fields"] == ["brand", "capacity"]
    assert grant["roles"] == ["front", "side"]
    click(screen, "退出登录")

    login(screen, recipient)
    expect(screen.locator("nav")).not_to_contain_text("应用访问")
    field(screen, "主体编号").fill(version["assetId"])
    field(screen, "项目编号").fill("catalog-a")
    click(screen, "检查用途")
    expect(screen.locator("main .badge")).to_have_text("可用")
    field(screen, "媒体用途与顺序").fill("back")
    click(screen, "检查用途")
    expect(screen.locator(".toast.error")).to_contain_text("访问")
    expect(screen.get_by_role("button", name="生成交付包")).to_have_count(0)


def test_withdraw_revision_and_restore_as_new_draft(api, screen):
    released = create_asset(api)
    asset_path = "assets/" + released["assetId"]
    original = api.call(asset_path)
    editor = api.user("editor")
    manager = api.user("rights")

    def open_history(identity):
        login(screen, identity)
        nav(screen, "档案库")
        click(screen, "打开 岚")
        click(screen, "版本对照")
        expect(screen.get_by_text("岚 · v1", exact=True)).to_be_visible()

    open_history(editor)
    expect(screen.get_by_role("button", name="撤回此版")).to_have_count(0)
    click(screen, "退出登录")
    open_history(manager)
    click(screen, "撤回此版")
    dialog = screen.get_by_role("dialog")
    expect(dialog).to_contain_text("岚 · v1")
    click(dialog, "撤回此版")
    expect(dialog.locator(".toast.error")).to_contain_text("操作依据")
    assert not api.call(asset_path + "/revisions")["items"][0]["withdrawal"]
    field(dialog, "操作依据").fill("服装版本待纠正")
    click(dialog, "撤回此版")
    expect(screen.locator("main")).to_contain_text("服装版本待纠正")
    for action in ("撤回此版", "管理访问", "检查用途", "复原为草稿"):
        expect(screen.get_by_role("button", name=action, exact=True)).to_have_count(0)
    withdrawn = api.call(asset_path + "/revisions")["items"][0]["withdrawal"]
    assert withdrawn["revisionId"] == released["revisionId"]
    assert withdrawn["actor"] == manager.call("me")["actor"]
    capture(screen, "withdrawal")
    screen.set_viewport_size({"width": 390, "height": 844})
    idle(screen)
    capture(screen, "withdrawal-390")
    screen.set_viewport_size({"width": 1440, "height": 900})
    click(screen, "与草稿比较")
    expect(dialog).to_contain_text("两版内容相同")
    click(dialog, "关闭")
    click(screen, "退出登录")
    login(screen, api.user("partner"))
    field(screen, "版本编号").fill(released["revisionId"])
    field(screen, "项目编号").fill("catalog")
    field(screen, "用途说明").fill("查阅旧版")
    click(screen, "提交申请")
    expect(screen.locator(".toast.error")).to_contain_text("该版本暂不可申请")
    assert not api.call("requests")["items"]
    click(screen, "退出登录")
    open_history(editor)
    click(screen, "复原为草稿")
    field(dialog, "操作依据").fill("基于历史版重新核对服装")
    click(dialog, "复原为草稿")
    expect(screen.locator("main .panel .badge")).to_have_text("草稿")
    expect(screen.get_by_text("最近发布版已撤回", exact=True)).to_be_visible()
    restored = api.call(asset_path)
    assert restored["draftId"] != original["draftId"]
    assert "reviewId" not in restored
    assert api.call(asset_path + "/revisions")["items"][0]["withdrawal"] == withdrawn


def test_evaluation_and_admin_index(api, screen):
    login(screen, api)
    nav(screen, "专业评测")
    click(screen, "新建评测")
    screen.locator("dialog input[type=checkbox]").first.check()
    click(screen, "开始评测")
    expect(screen.locator("main select")).to_have_count(3)
    screen.locator("main select").first.select_option("yes")
    screen.locator("main textarea").first.fill("试验输入")
    screen.get_by_role("button", name="提交判断").first.click()
    expect(screen.locator("main select")).to_have_count(2)
    nav(screen, "工作区管理")
    click(screen, "预算与费用")
    field(screen, "账本名称").fill("test")
    field(screen, "费用上限（分）").fill("10")
    click(screen, "建立账本")
    expect(screen.locator("main")).to_contain_text("上限 10")
    click(screen, "检索索引")
    click(screen, "构建下一批")
    click(screen, "切换索引")
    click(screen, "确认切换索引")
    expect(screen.locator("main strong").first).to_have_text("detail-v1")
    click(screen, "回滚索引")
    click(screen, "确认回滚索引")
    expect(screen.locator("main strong").first).to_have_text("balanced-v1")


def test_consumer_supplement(api, screen):
    rev = create_asset(api)
    app_user = api.user("consumer")
    login(screen, app_user)
    nav(screen, "补件申请")
    click(screen, "申请补件")
    field(screen, "主体编号").fill(rev["assetId"])
    field(screen, "项目编号").fill("catalog")
    field(screen, "补件要求").fill("侧面定妆")
    click(screen, "提交补件")
    expect(screen.locator("main")).to_contain_text("待答复")
    expect(screen.locator("main")).not_to_contain_text("定向制作")
    click(screen, "退出登录")
    login(screen, api)
    nav(screen, "补件申请")
    click(screen, "答复补件")
    field(screen, "答复内容").fill("已排入拍摄")
    click(screen, "提交答复")
    expect(screen.locator("main")).to_contain_text("已排入拍摄")
    click(screen, "退出登录")
    login(screen, app_user)
    nav(screen, "补件申请")
    expect(screen.locator("main")).to_contain_text("已排入拍摄")


def test_opt_in_specialist_reviews(api, screen, monkeypatch):
    from assets import specialists

    def simulated_opinion(model, expert, instruction, brief, anchors):
        return {
            "model": model,
            "result": {
                "rationale": "便于辨认角色",
                "verification": ["服装与样片"],
                "missing": ["背面"],
                "design": f"{expert}建议保留蓝色围裙",
            },
        }

    monkeypatch.delenv("ASSETS_OLLAMA_MODEL", raising=False)
    monkeypatch.setenv("ASSETS_LOCAL_INFERENCE_MINOR", "0")
    monkeypatch.setattr(specialists, "consult", simulated_opinion)
    login(screen, api)
    nav(screen, "制作中心")
    expect(field(screen, "工序选择")).to_be_visible()
    invite = field(screen, "邀请本机模型参与专业复核")
    expect(invite).to_have_count(0)

    monkeypatch.setenv("ASSETS_OLLAMA_MODEL", "simulated")
    nav(screen, "制作中心")
    expect(invite).not_to_be_checked()
    field(screen, "简述制作目标").fill("蓝围裙讲解员与乡村场景")
    with screen.expect_request("**/v1/plans") as rule_request:
        click(screen, "生成计划")
    assert "localExperts" not in rule_request.value.post_data_json
    dialog = screen.get_by_role("dialog", name="核对制作计划")
    expect(dialog).to_be_visible()
    expect(dialog).not_to_contain_text("本机模型意见")
    click(dialog, "关闭")

    invite.check()
    with screen.expect_request("**/v1/plans") as model_request:
        click(screen, "生成计划")
    assert model_request.value.post_data_json["localExperts"] is True
    character = dialog.locator("summary").filter(has_text="人物造型")
    expect(character).to_contain_text("4 项待补 / 0 处冲突")
    character.click()
    expect(dialog.get_by_text("待补 造型、衣着、表情、姿态", exact=True)).to_be_visible()
    recommendation = dialog.get_by_text("人物造型建议保留蓝色围裙", exact=True)
    expect(recommendation).to_be_visible()
    capture(screen, "simulated-opinion")
    click(dialog, "关闭")
    click(screen, "已存计划")
    screen.get_by_role("button", name="查看计划").first.click()
    character.click()
    expect(recommendation).to_be_visible()
    assert not api.call("jobs")["items"]
