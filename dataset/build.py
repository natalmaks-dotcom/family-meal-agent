"""Rebuild fictional documents and their labels from authored source text."""

import json
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

ROOT = Path(__file__).parent
DAYS = "Montag Dienstag Mittwoch Donnerstag Freitag".split()
MENUS = {
    "clean": [
        "Reis mit Erbsen",
        "Nudeln mit Tomatensoße",
        "Kartoffeln mit Quark",
        "Lachs mit Brokkoli",
        "Milchreis mit Zimt",
    ],
    "photo": [
        "Hirse mit Kürbis",
        "Spätzle mit Käse",
        "Hähnchen mit Möhren",
        "Bulgur mit Gurken",
        "Pizza mit Paprika",
    ],
    "partial": [
        "Penne mit Spinat",
        "Gnocchi mit Pilzen",
        "",
        "Couscous mit Bohnen",
        "Suppe mit Linsen",
    ],
    "columns": [
        "Tofu mit Reis",
        "Fisch mit Gemüse",
        "Polenta mit Mais",
        "Pasta mit Pesto",
        "Brot mit Ei",
    ],
}


def render(case, source):
    image = Image.new("RGB", (1500, 880), "#fffdf5")
    draw = ImageDraw.Draw(image)

    def label(x, y, text, size, bold=False):
        font = ImageFont.truetype(
            "DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf", size
        )
        draw.text(
            (x, y),
            text,
            font=font,
            fill="#183d42",
            anchor="mm",
            align="center",
            spacing=16,
        )

    label(750, 95, "Kita   /   Mittagessen der Woche", 55, True)
    meals = []
    for i, (day, text) in enumerate(zip(DAYS, source, strict=True)):
        hidden = case == "partial" and i == 1
        color = ["#daeee4", "#fae7cc"][i % 2]
        if case == "columns":
            x = 190 + i * 280
            draw.rounded_rectangle((x - 135, 220, x + 135, 690), 22, color)
            label(x, 300, day, 32, True)
            label(x, 490, text.replace(" ", "\n"), 37)
        else:
            y = 235 + 125 * i
            draw.rounded_rectangle((70, y - 56, 1430, y + 56), 18, color)
            label(290, y, day, 40, True)
            label(920, y, text, 45)
            if hidden:
                draw.polygon(
                    [(500, y - 45), (1330, y - 54), (1320, y + 48), (490, y + 54)],
                    "#555961",
                )
        visible = "" if hidden else text
        meals.append(
            dict(
                day=day,
                text=visible,
                ingredients=visible.split(" mit ") if visible else [],
                status="unreadable" if hidden else "readable" if text else "missing",
            )
        )
    if case == "photo":
        image = image.rotate(
            -3, resample=Image.Resampling.BICUBIC, expand=True, fillcolor="#675e52"
        )
        shadow = (
            Image.linear_gradient("L").resize(image.size).point(lambda n: 95 + n * 0.6)
        )
        image = Image.composite(image, Image.new("RGB", image.size), shadow).filter(
            ImageFilter.GaussianBlur(1.5)
        )
        image.save(ROOT / "photo.jpg", quality=40)
    else:
        image.save(ROOT / f"{case}.png")
    truth = dict(id=case, original=dict(zip(DAYS, source)), expected=dict(meals=meals))
    (ROOT / f"{case}.json").write_text(
        json.dumps(truth, ensure_ascii=False, indent=2) + "\n", encoding="utf8"
    )


if __name__ == "__main__":
    for case, source in MENUS.items():
        render(case, source)
