#!/usr/bin/env python3
"""生成测试用驾照 PDF（合成件）。

目标：版式与 corpus 里那 5 份扫描件对应国家一致，但数据全部为占位符，
并且带明显的 TEST / 无效 水印，用于 PDF 翻译引擎的版式还原与 OCR 测试。

输出：600 dpi 光栅卡片 → 单页 PDF，页面尺寸与参考件接近（ID-1 比例 1.58）。
"""
import os
from PIL import Image, ImageDraw, ImageFont

OUT = os.path.expanduser("~/personal-project/fidelPDF/corpus/06_seo_scenarios/drivers_license")
FONT_DIR = "/System/Library/Fonts/Supplemental"
DPI = 300

# 参考件页面尺寸（pt），做成一致以便对齐
PAGE = {
    "FI": (360.0, 230.76),
    "NO": (501.84, 325.8),
    "BR": (375.12, 236.88),
    "AR": (468.0, 295.92),
    "WA": (561.6, 362.16),
}


def font(name, size):
    path = os.path.join(FONT_DIR, name)
    return ImageFont.truetype(path, size)


def fit(draw, text, f, max_w):
    """超宽时逐步缩小字号"""
    size = f.size
    while size > 8:
        if draw.textlength(text, font=f) <= max_w:
            return f
        size -= 2
        f = font(f.path.split("/")[-1], size)
    return f


def watermark(img):
    """平铺 TEST / 无效 水印"""
    layer = Image.new("RGBA", img.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    f = font("Arial Bold.ttf", int(img.height * 0.075))
    text = "TEST · 样本 · NOT VALID"
    w = d.textlength(text, font=f)
    step_x, step_y = int(w * 1.25), int(img.height * 0.40)
    for y in range(-img.height // 4, img.height, step_y):
        for x in range(-int(w), img.width, step_x):
            d.text((x, y), text, font=f, fill=(205, 25, 25, 52))
    return Image.alpha_composite(img.convert("RGBA"), layer).convert("RGB")


def guilloche(img, tint=(228, 235, 245)):
    """淡色防伪底纹（斜线网格），模拟真实卡片的印刷质感"""
    layer = Image.new("RGBA", img.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    step = max(8, img.height // 60)
    for i in range(-img.height, img.width, step):
        d.line([(i, 0), (i + img.height, img.height)], fill=tint + (255,), width=1)
        d.line([(i, img.height), (i + img.height, 0)], fill=tint + (255,), width=1)
    return Image.alpha_composite(img.convert("RGBA"), layer).convert("RGB")


def eu_stars_row(d, x, y, w, h, color=(255, 204, 0)):
    """欧盟星环示意（简化：一排小星）"""
    r = h * 0.16
    n = 12
    for i in range(n):
        cx = x + w * (i + 0.5) / n
        cy = y + h / 2
        d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=color)


def photo_box(d, x, y, w, h):
    d.rectangle([x, y, x + w, y + h], fill=(206, 210, 216), outline=(120, 126, 134), width=3)
    # 简化人像剪影
    cx, cy = x + w / 2, y + h * 0.42
    r = w * 0.18
    d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=(150, 156, 164))
    d.ellipse([cx - w * 0.30, y + h * 0.62, cx + w * 0.30, y + h * 1.15], fill=(150, 156, 164))
    f = font("Arial.ttf", int(h * 0.09))
    d.rectangle([x, y + h * 0.86, x + w, y + h], fill=(70, 76, 84))
    d.text((x + 6, y + h * 0.87), "PHOTO", font=f, fill=(255, 255, 255))


def field(d, x, y, label, value, lf, vf, max_w):
    d.text((x, y), label, font=lf, fill=(60, 66, 74))
    vf2 = fit(d, value, vf, max_w)
    d.text((x, y + lf.size + 4), value, font=vf2, fill=(20, 24, 30))


def make(kind, spec):
    pw, ph = PAGE[kind]
    W, H = int(pw / 72 * DPI), int(ph / 72 * DPI)
    img = Image.new("RGB", (W, H), (250, 251, 253))
    img = guilloche(img)
    d = ImageDraw.Draw(img)
    m = int(W * 0.028)

    # 外框
    d.rounded_rectangle([m // 2, m // 2, W - m // 2, H - m // 2], radius=int(H * 0.035),
                        outline=(120, 128, 138), width=max(3, int(H * 0.006)))

    # 顶部色带
    bar_h = int(H * 0.145)
    d.rectangle([m // 2, m // 2, W - m // 2, m // 2 + bar_h], fill=spec["bar"])
    if spec.get("stars"):
        eu_stars_row(d, m, m // 2 + bar_h * 0.16, W - 2 * m, bar_h * 0.30)

    f_country = font("Arial Bold.ttf", int(H * 0.072))
    f_title = font("Arial Bold.ttf", int(H * 0.060))
    d.text((m, m // 2 + bar_h * 0.40), spec["country"], font=f_country, fill=(255, 255, 255))
    tw = d.textlength(spec["title"], font=f_title)
    d.text((W - m - tw, m // 2 + bar_h * 0.44), spec["title"], font=f_title, fill=(255, 255, 255))

    # 照片
    ph_w, ph_h = int(W * 0.20), int(H * 0.44)
    photo_box(d, m, m // 2 + bar_h + int(H * 0.05), ph_w, ph_h)

    # 字段区
    fx = m + ph_w + int(W * 0.045)
    fy = m // 2 + bar_h + int(H * 0.04)
    f_label = font("Arial.ttf", int(H * 0.036))
    f_value = font("Arial Bold.ttf", int(H * 0.052))
    line_h = int(H * 0.115)
    max_w = W - fx - m

    for i, (label, value) in enumerate(spec["fields"]):
        col, row = i % 2, i // 2
        x = fx + col * (max_w * 0.52)
        y = fy + row * line_h
        field(d, x, y, label, value, f_label, f_value, max_w * 0.46)

    # 类别栏
    cy = H - m - int(H * 0.26)
    d.line([m, cy, W - m, cy], fill=(150, 158, 168), width=max(2, int(H * 0.004)))
    d.text((m, cy + int(H * 0.012)), spec["cat_label"], font=f_label, fill=(60, 66, 74))
    cats = spec["cats"]
    bw = (W - 2 * m) / len(cats)
    f_cat = font("Arial Bold.ttf", int(H * 0.048))
    for i, c in enumerate(cats):
        cx = m + i * bw
        d.rectangle([cx, cy + int(H * 0.075), cx + bw * 0.86, cy + int(H * 0.175)],
                    outline=(140, 148, 158), width=2, fill=(255, 255, 255))
        d.text((cx + bw * 0.18, cy + int(H * 0.088)), c, font=f_cat, fill=(20, 24, 30))

    # 底部说明
    f_small = font("Arial.ttf", int(H * 0.030))
    d.text((m, H - m - int(H * 0.055)), spec["footer"], font=f_small, fill=(110, 116, 124))

    # 底部红色声明条
    d = ImageDraw.Draw(img)
    band_h = int(H * 0.052)
    d.rectangle([m // 2, H - m // 2 - band_h, W - m // 2, H - m // 2], fill=(178, 24, 24))
    f_band = font("Arial Bold.ttf", int(band_h * 0.62))
    bt = "TEST DOCUMENT — NOT VALID · 测试样品，无效证件"
    bw2 = d.textlength(bt, font=f_band)
    d.text(((W - bw2) / 2, H - m // 2 - band_h * 0.82), bt, font=f_band, fill=(255, 255, 255))

    # 水印
    img = watermark(img)

    dst_img = "/tmp/dl_test_%s.png" % kind
    img.save(dst_img, "PNG")
    out = os.path.join(OUT, spec["filename"])
    img.save(out, "PDF", resolution=DPI)
    print(f"{os.path.basename(out):<52}{W}x{H}px  {os.path.getsize(out)//1024}KB")


SPECS = {
    "FI": {
        "filename": "合成_芬兰语_芬兰欧盟驾照_测试件_2019.pdf",
        "country": "SUOMI  FINLAND",
        "title": "AJOKORTTI · KÖRKORT",
        "bar": (20, 60, 120),
        "stars": True,
        "fields": [
            ("1. Sukunimi", "TESTINEN"),
            ("2. Etunimet", "MATTI SAMULI"),
            ("3. Syntymäaika", "01.01.1990"),
            ("4a. Myönnetty", "15.03.2019"),
            ("4b. Voimassa", "14.03.2034"),
            ("4c. Myöntäjä", "Poliisi"),
            ("5. Ajokortin nro", "FI-TEST-0001"),
            ("8. Osoite", "Testikatu 1, 00100 Helsinki"),
        ],
        "cat_label": "9. Ajoneuvoluokat",
        "cats": ["AM", "A1", "A2", "A", "B", "BE"],
        "footer": "TESTIKORTTI — EI VOIMASSA / TEST CARD — NOT VALID",
    },
    "NO": {
        "filename": "合成_挪威语_挪威EEA驾照_测试件_2022.pdf",
        "country": "NORGE  NORWAY",
        "title": "FØRERKORT",
        "bar": (140, 20, 30),
        "stars": True,
        "fields": [
            ("1. Etternavn", "TESTESEN"),
            ("2. Fornavn", "OLA NORDMANN"),
            ("3. Fødselsdato", "01.01.1990"),
            ("4a. Utstedt", "10.05.2022"),
            ("4b. Gyldig til", "09.05.2037"),
            ("4c. Utsteder", "Statens vegvesen"),
            ("5. Førerkortnr.", "NO-TEST-0002"),
            ("8. Adresse", "Testveien 2, 0150 Oslo"),
        ],
        "cat_label": "9. Klasser",
        "cats": ["AM", "A2", "A", "B", "BE"],
        "footer": "TESTKORT — IKKE GYLDIG / TEST CARD — NOT VALID",
    },
    "BR": {
        "filename": "合成_葡萄牙语_巴西国家驾照_测试件_2017.pdf",
        "country": "REPÚBLICA FEDERATIVA DO BRASIL",
        "title": "CARTEIRA NACIONAL DE HABILITAÇÃO",
        "bar": (0, 105, 62),
        "stars": False,
        "fields": [
            ("NOME", "TESTE DA SILVA"),
            ("DOC. IDENTIDADE", "0000000-0"),
            ("CPF", "000.000.000-00"),
            ("DATA NASCIMENTO", "01/01/1990"),
            ("FILIAÇÃO", "TESTE PAI / TESTE MÃE"),
            ("Nº REGISTRO", "00000000000"),
            ("VALIDADE", "01/01/2027"),
            ("LOCAL / DATA EMISSÃO", "SÃO PAULO - 01/01/2017"),
        ],
        "cat_label": "CAT. HAB.",
        "cats": ["A", "B", "AB"],
        "footer": "DOCUMENTO DE TESTE — SEM VALIDADE LEGAL / TEST DOCUMENT",
    },
    "AR": {
        "filename": "合成_西班牙语_阿根廷国家驾照_测试件_2017.pdf",
        "country": "REPÚBLICA ARGENTINA",
        "title": "LICENCIA NACIONAL DE CONDUCIR",
        "bar": (0, 90, 150),
        "stars": False,
        "fields": [
            ("APELLIDO", "PRUEBA"),
            ("NOMBRE", "JUAN CARLOS"),
            ("Nº DOCUMENTO", "00.000.000"),
            ("FECHA NACIMIENTO", "01/01/1990"),
            ("CLASE", "B1"),
            ("FECHA EMISIÓN", "01/01/2017"),
            ("FECHA VENCIMIENTO", "01/01/2022"),
            ("LUGAR DE EMISIÓN", "CABA"),
        ],
        "cat_label": "CLASES HABILITADAS",
        "cats": ["A", "B1", "B2"],
        "footer": "DOCUMENTO DE PRUEBA — SIN VALIDEZ / TEST ONLY",
    },
    "WA": {
        "filename": "合成_英语_美国华盛顿州驾照_测试件_2018.pdf",
        "country": "WASHINGTON STATE",
        "title": "DRIVER LICENSE",
        "bar": (0, 55, 100),
        "stars": False,
        "fields": [
            ("1 SURNAME", "SAMPLE"),
            ("2 GIVEN NAMES", "JORDAN A"),
            ("3 DOB", "01/01/1990"),
            ("4b EXPIRES", "01/01/2026"),
            ("4a ISSUED", "01/01/2018"),
            ("5 DL NUMBER", "WDLTEST000AB"),
            ("8 ADDRESS", "100 TEST ST APT 1, OLYMPIA WA 98501"),
            ("9 CLASS", "D"),
        ],
        "cat_label": "RESTRICTIONS / ENDORSEMENTS",
        "cats": ["CORR LENS", "NONE"],
        "footer": "SPECIMEN — NOT A VALID DRIVER LICENSE / TEST ONLY",
    },
}

if __name__ == "__main__":
    for k in ("FI", "NO", "BR", "AR", "WA"):
        make(k, SPECS[k])
