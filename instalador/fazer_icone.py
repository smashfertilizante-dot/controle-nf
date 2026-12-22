# Desenha o ícone do ControleNF a partir do favicon.svg (F + folha da Fitthos) e salva em .ico
from PIL import Image, ImageDraw

S = 16  # 64 x 16 = 1024 px, depois reduz (fica liso)
VERDE = (7, 91, 75, 255)


def p(x, y):
    return (x * S, y * S)


def cubica(a, c1, c2, b, n=40):
    pts = []
    for i in range(n + 1):
        t = i / n
        x = (1-t)**3*a[0] + 3*(1-t)**2*t*c1[0] + 3*(1-t)*t**2*c2[0] + t**3*b[0]
        y = (1-t)**3*a[1] + 3*(1-t)**2*t*c1[1] + 3*(1-t)*t**2*c2[1] + t**3*b[1]
        pts.append(p(x, y))
    return pts


img = Image.new("RGBA", (64 * S, 64 * S), (255, 255, 255, 0))
d = ImageDraw.Draw(img)
# fundo branco arredondado, para aparecer bem na área de trabalho escura ou clara
d.rounded_rectangle((0, 0, 64 * S - 1, 64 * S - 1), radius=12 * S, fill=(255, 255, 255, 255))
r = 4 * S
d.rounded_rectangle((*p(27, 6), *p(40, 58)), radius=r, fill=VERDE)   # haste do F
d.rounded_rectangle((*p(27, 6), *p(58, 20)), radius=r, fill=VERDE)   # barra de cima
d.rounded_rectangle((*p(27, 28), *p(56, 41)), radius=r, fill=VERDE)  # barra do meio
folha = cubica((4, 26), (14, 22), (23, 25), (27, 34)) + cubica((27, 34), (18, 38), (9, 36), (4, 26))
d.polygon(folha, fill=VERDE)
d.line(cubica((9, 27), (15, 28), (20, 31), (24, 36)), fill=(255, 255, 255, 255), width=2 * S, joint="curve")

img = img.resize((256, 256), Image.LANCZOS)
img.save("controlenf.ico", sizes=[(256, 256), (128, 128), (64, 64), (48, 48), (32, 32), (16, 16)])
img.save("controlenf-preview.png")
print("ok")
