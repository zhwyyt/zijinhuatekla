"""Display millimetre dimensions already measured at the rim."""


def rim_label(fact):
    def mm(value):
        return f"{value:.1f}".rstrip("0").rstrip(".")

    kind = fact["kind"]
    if kind == "CIRCLE":
        return f"圆孔 Ø{mm(fact['diameterMm'])} mm"
    if kind == "UNRESOLVED":
        return "孔口尺寸待核"
    names = dict(SLOT="长圆孔", RECTANGLE="矩形孔", CHAMFERED_RECTANGLE="倒角矩形孔", ROUNDED_RECTANGLE="四圆角矩形孔", OTHER="异形孔外包")
    text = f"{names[kind]} {mm(fact['lengthMm'])}×{mm(fact['widthMm'])} mm"
    if kind == "ROUNDED_RECTANGLE":
        radii = ["R" + mm(c["radiusMm"]) for c in fact["corners"]]
        text += "（四角 " + "、".join(radii) + "）"
    if kind == "SLOT":
        text += f"（端部 R{mm(fact['endRadiusMm'])}）"
    if kind == "CHAMFERED_RECTANGLE":
        sizes = [f"{mm(c['setbacksMm'][0])}×{mm(c['setbacksMm'][1])}" for c in fact["chamfers"]]
        text += f"（倒角 {'、'.join(sizes)} mm）"
    return text
