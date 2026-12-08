import math

from PIL import Image, ImageDraw


def toolbar_icon(name, ink):
    """Draw all toolbar icons in the same 20 px box, with supersampling."""
    factor = 4
    image = Image.new("RGBA", (20*factor, 20*factor))
    draw = ImageDraw.Draw(image)

    def line(*points):
        draw.line([(round(x*factor), round(y*factor)) for x, y in points],
                  fill=ink, width=2*factor, joint="curve")

    def box(bounds):
        return tuple(round(value*factor) for value in bounds)

    def ring(bounds):
        draw.ellipse(box(bounds), outline=ink, width=2*factor)

    if name in ("play", "previous", "next", "first", "last"):
        draw.polygon([box(point) for point in ((6, 3), (16, 10), (6, 17))], fill=ink)
        if name in ("next", "first", "last"):
            line((18, 4), (18, 16))
        if name in ("first", "previous"):
            image = image.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
    elif name == "pause":
        for x in (5, 12):
            draw.rounded_rectangle(box((x, 4, x+3, 16)), radius=factor, fill=ink)
    elif name in ("undo", "redo", "relink"):
        draw.arc(box((4, 6, 17, 18)), 180, 335, fill=ink, width=2*factor)
        line((8, 3), (4, 6), (8, 9))
        if name != "undo":
            image = image.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
    elif name == "cut":
        ring((3, 11, 8, 16))
        ring((11, 11, 16, 16))
        line((7, 12), (15, 3))
        line((12, 12), (4, 3))
    elif name == "delete":
        line((4, 6), (16, 6))
        line((8, 4), (12, 4))
        line((6, 8), (7, 16), (13, 16), (14, 8))
        line((10, 9), (10, 14))
    elif name == "seek":
        line((3, 10), (14, 10))
        line((9, 5), (14, 10), (9, 15))
        line((17, 4), (17, 16))
    elif name == "effects":
        ring((5, 5, 15, 15))
        ring((8, 8, 12, 12))
        for i in range(8):
            angle = i*math.tau/8
            dx, dy = math.cos(angle), math.sin(angle)
            line((10+5*dx, 10+5*dy), (10+7.5*dx, 10+7.5*dy))
    elif name == "title":
        line((4, 5), (16, 5))
        line((10, 5), (10, 16))
        line((7, 16), (13, 16))
    elif name == "more":
        for x in (4, 10, 16):
            draw.ellipse(box((x-1.4, 8.6, x+1.4, 11.4)), fill=ink)
    elif name == "loop":
        line((4, 8), (4, 5), (15, 5), (12, 2))
        line((15, 5), (12, 8))
        line((16, 12), (16, 15), (5, 15), (8, 12))
        line((5, 15), (8, 18))
    elif name == "snap":
        draw.arc(box((4, 5, 16, 17)), 0, 180, fill=ink, width=2*factor)
        line((4, 5), (4, 11))
        line((16, 5), (16, 11))
    elif name == "lock":
        draw.arc(box((6, 3, 14, 12)), 180, 360, fill=ink, width=2*factor)
        draw.rounded_rectangle(box((4, 8, 16, 16)), radius=factor, outline=ink, width=2*factor)
    elif name == "add":
        line((4, 10), (16, 10))
        line((10, 4), (10, 16))
    return image.resize((20, 20), Image.Resampling.LANCZOS)


