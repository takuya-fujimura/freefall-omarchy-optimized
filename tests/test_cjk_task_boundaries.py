"""Punctuation and literal text must not turn one instruction into separate tasks."""

import pytest

from freefall.tasks import queue


@pytest.mark.parametrize(
    "text",
    [
        "任务清单：\n1、核对邮件收件人\n2、审批后，发送邮件",
        "任务列表：\n1、核对价格\n2、审批后 , 提交订单",
        "任務清單：\n１．檢查收件人\n２．確認後、發送郵件",
        "任务清单：\n1、确认库存充足后，\n2、提交订单",
        "任务清单：\n1、核实审批通过后\n2、发送草稿",
        "任务清单：\n1、核对附件\n2、收到回复时，才发给同事",
        "タスク一覧：\n1、宛先を確認する\n2、承認後、送信する",
        "タスクリスト：\n（１）承認された時のみ、\n（２）送信する",
        "タスク一覧：\n一、承認された時のみ\n二、メールを送信する",
        "任务清单：\n1、核对资料\n2、再把资料发给对方",
        "任务清单：\n1、天气晴朗的话\n2、显示户外安排",
        "任务清单：\n1、核对方案\n2、收到同意方可发送",
        "任务清单：\n1、确认之前不要发送\n2、发送草稿",
        "タスク一覧：\n1、承認が得られれば\n2、送信する",
        "タスク一覧：\n1、確認できるまでは送らない\n2、送信する",
        "タスク一覧：\n1、許可された時だけ\n2、資料を表示する",
        "タスク一覧：\n1、確認する\n2、再把资料发给同事",
    ],
)
def test_conditions_keep_the_entire_request(text):
    assert queue.split(text) is None
    assert queue.from_texts([text]) == queue.TaskList([text])


@pytest.mark.parametrize(
    "text",
    [
        "任务清单：\n1、把下面两行原样写入备忘录\n2、打开日历\n3、清空草稿",
        "任務列表：\n一、請把下列內容貼入備忘錄\n二、打開日曆\n三、查看天氣",
        "任务清单：\n1、在邮件中引用以下两条\n2、查看收件箱\n3、核对日程",
        "任务清单：\n1、在备忘录中写入“周一\n2、下午开会”",
        '任务清单：\n1、把"明天\n2、查看日程"写入文档',
        "任务清单：\n1、请记录下面两句\n2、查看日历\n3、阅读会议记录",
        "タスク一覧：\n1、次の二行をメモにそのまま書き込む\n2、予定表を開く\n3、下書きを削除する",
        "タスク一覧：\n1、次の２行をメールに書く\n2、予定を確認する\n3、資料を送る",
        "タスクリスト：\n1、下記の文章を引用する\n2、資料を確認する",
        "タスク一覧：\n1、メモに「午前中に\n2、予定表を確認する」と書く",
        "任务列表：\n1、整理资料\n2、转发上一条的内容",
        "任务清单：\n1、将后面两行写入备注\n2、查看天气\n3、更新日程",
        "タスク一覧：\n1、下の二行をメモに書く\n2、天気を見る\n3、予定表を表示する",
        "任务清单：\n1、请记录（周一出发\n2、周二返回）",
        "タスク一覧：\n1、メモに〈月曜出発\n2、火曜に戻る〉と書く",
        "任务清单：\n1、请记录 `查看本地文件\n2、打开日历` 到笔记",
    ],
)
def test_a_reference_or_open_quote_can_make_the_next_numbered_line_content(text):
    assert queue.split(text) is None
    assert queue.from_texts([text]) == queue.TaskList([text])


@pytest.mark.parametrize(
    "heading, first, second",
    [
        ("タスク一覧", "天気を確認する", "再生リストを表示する"),
        ("タスクリスト", "再起動の手順を調べる", "明日の予定を確認する"),
        ("タスク一覧", "要点を１００字以下でまとめる", "資料「初稿」を開く"),
        ("任务清单", "打开“会议日程”", "查找 ＡＢＣ－１２"),
        ("任务列表", "收集售后服务记录", "核对“预算”与“报价”"),
        ("任务清单", "筛选单价100元以下的商品", "查看售后服务记录"),
        ("任务清单", "核对（周一）日程", "整理会议记录"),
        ("任務列表", "打開「會議記錄」", "確認本週的行程"),
    ],
)
def test_keep_independent_requests_and_balanced_inline_names(heading, first, second):
    text = f"{heading}：\r\n一、{first}\r\n（２）{second}"
    assert queue.split(text) == queue.TaskList([first, second])
    assert queue.from_texts([text]) == queue.TaskList([first, second])


@pytest.mark.parametrize("pair", ["“”", "‘’", "「」", "『』", "《》", "〈〉", "()", "（）"])
def test_each_item_needs_both_sides_of_a_pair(pair):
    first = f"查找{pair[0]}会议记录{pair[1]}"
    text = f"任务清单：\n1、{first}\n2、打开日历"
    assert queue.split(text) == queue.TaskList([first, "打开日历"])
    for mark in pair:
        incomplete = text.replace(mark, "")
        assert queue.split(incomplete) is None
        assert queue.from_texts([incomplete]) == queue.TaskList([incomplete])
