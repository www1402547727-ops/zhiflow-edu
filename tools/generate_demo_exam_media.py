from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw, ImageFont


ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "miniprogram" / "assets" / "demo"
WIDTH = 1200
HEIGHT = 800

INK = "#243029"
MUTED = "#657169"
GREEN = "#1f7a50"
RED = "#c84b45"
BLUE = "#356f9d"
PAPER = "#fffefa"
LINE = "#d9ded9"


def font(size: int, bold: bool = False, handwritten: bool = False) -> ImageFont.FreeTypeFont:
    if handwritten:
        path = Path("C:/Windows/Fonts/simkai.ttf")
    else:
        path = Path("C:/Windows/Fonts/simhei.ttf" if bold else "C:/Windows/Fonts/Deng.ttf")
    return ImageFont.truetype(str(path), size)


def text(
    draw: ImageDraw.ImageDraw,
    xy: tuple[int, int],
    value: str,
    size: int,
    *,
    fill: str = INK,
    bold: bool = False,
    handwritten: bool = False,
    anchor: str | None = None,
) -> None:
    draw.text(
        xy,
        value,
        font=font(size, bold=bold, handwritten=handwritten),
        fill=fill,
        anchor=anchor,
    )


def paper_base() -> tuple[Image.Image, ImageDraw.ImageDraw]:
    image = Image.new("RGB", (WIDTH, HEIGHT), "#e8ece7")
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle(
        (28, 20, WIDTH - 28, HEIGHT - 20),
        radius=14,
        fill=PAPER,
        outline="#cbd2cc",
        width=3,
    )
    return image, draw


def make_exam_paper() -> None:
    image, draw = paper_base()
    text(draw, (600, 62), "演示中学 · 初三数学阶段测试", 40, bold=True, anchor="ma")
    text(draw, (600, 112), "满分：120 分    考试时间：90 分钟", 22, fill=MUTED, anchor="ma")
    draw.line((75, 150, WIDTH - 75, 150), fill=LINE, width=2)

    text(draw, (82, 178), "一、选择题（每题 3 分）", 25, bold=True)
    questions = [
        "1. 下列函数中，属于二次函数的是（    ）",
        "2. 抛物线 y = x² - 4x + 3 的顶点坐标是（    ）",
        "3. 若二次函数图像开口向下，则二次项系数满足（    ）",
    ]
    y = 220
    for question in questions:
        text(draw, (96, y), question, 22)
        text(draw, (122, y + 37), "A. 条件一        B. 条件二        C. 条件三        D. 条件四", 18, fill=MUTED)
        y += 100

    draw.line((75, 500, WIDTH - 75, 500), fill=LINE, width=2)
    text(draw, (82, 525), "二、解答题", 25, bold=True)
    text(draw, (96, 568), "4. 已知二次函数 y = x² - 6x + 5。", 23)
    text(draw, (120, 610), "（1）求它的对称轴和顶点坐标；", 21, fill=MUTED)
    text(draw, (120, 648), "（2）结合图像说明当 x 取何值时，y 随 x 增大而增大。", 21, fill=MUTED)

    draw.ellipse((1040, 58, 1140, 136), outline=RED, width=5)
    text(draw, (1090, 96), "108", 42, fill=RED, bold=True, anchor="mm")
    text(draw, (1090, 151), "得分", 18, fill=RED, anchor="ma")
    draw.line((1060, 675, 1100, 715), fill=RED, width=6)
    draw.line((1100, 715, 1160, 630), fill=RED, width=6)

    image.save(OUTPUT / "demo-exam-paper.png", optimize=True)


def make_answer_sheet() -> None:
    image, draw = paper_base()
    text(draw, (600, 58), "数学答题卡", 42, bold=True, anchor="ma")
    text(draw, (88, 118), "姓名：演示学生甲", 23)
    text(draw, (430, 118), "班级：初三（1）班", 23)
    text(draw, (785, 118), "考场：03", 23)
    draw.line((75, 160, WIDTH - 75, 160), fill=LINE, width=2)

    text(draw, (84, 188), "一、选择题", 26, bold=True)
    for index, answer in enumerate(["A", "C", "B", "D", "A", "B"], start=1):
        column = (index - 1) % 3
        row = (index - 1) // 3
        x = 100 + column * 245
        y = 236 + row * 112
        text(draw, (x, y), f"{index}.", 22, bold=True)
        for option_index, option in enumerate(["A", "B", "C", "D"]):
            cx = x + 48 + option_index * 43
            draw.ellipse((cx - 14, y + 7, cx + 14, y + 35), outline="#b9c3ba", width=2)
            text(draw, (cx, y + 21), option, 15, fill=MUTED, anchor="mm")
            if option == answer:
                draw.ellipse((cx - 12, y + 9, cx + 12, y + 33), fill=BLUE)

    draw.line((75, 472, WIDTH - 75, 472), fill=LINE, width=2)
    text(draw, (84, 500), "二、解答题", 26, bold=True)
    draw.rounded_rectangle((90, 548, 545, 728), radius=8, outline="#bcc6be", width=2)
    draw.rounded_rectangle((610, 548, 1105, 728), radius=8, outline="#bcc6be", width=2)
    text(draw, (110, 568), "4.（1）y = x^2 - 6x + 5", 21, handwritten=True, fill=BLUE)
    text(draw, (110, 610), "      = (x - 3)^2 - 4", 21, handwritten=True, fill=BLUE)
    text(draw, (110, 652), "对称轴：x = 3，顶点 (3, -4)", 21, handwritten=True, fill=BLUE)
    text(draw, (630, 568), "（2）开口向上，对称轴为 x = 3，", 20, handwritten=True, fill=BLUE)
    text(draw, (630, 610), "所以当 x > 3 时，y 随 x 增大而增大。", 20, handwritten=True, fill=BLUE)
    text(draw, (630, 662), "先画草图，再结合增减性判断。", 18, handwritten=True, fill=GREEN)

    draw.ellipse((1040, 56, 1140, 134), outline=RED, width=5)
    text(draw, (1090, 94), "108", 42, fill=RED, bold=True, anchor="mm")
    text(draw, (1090, 148), "阅卷得分", 18, fill=RED, anchor="ma")
    draw.line((1055, 358, 1095, 398), fill=RED, width=6)
    draw.line((1095, 398, 1155, 316), fill=RED, width=6)

    image.save(OUTPUT / "demo-answer-sheet.png", optimize=True)


def main() -> None:
    OUTPUT.mkdir(parents=True, exist_ok=True)
    make_exam_paper()
    make_answer_sheet()
    print(f"generated demo media in {OUTPUT}")


if __name__ == "__main__":
    main()
