"""Proportional paired bars, rendered locally from Phase 5 counts. No network or raw cases."""
from pathlib import Path


def _fonts():
    try:
        import PIL.ImageFont
    except ImportError:
        return None
    fonts = [('C:/Windows/Fonts/msyh.ttc', 'C:/Windows/Fonts/msyhbd.ttc'),
             ('/System/Library/Fonts/PingFang.ttc', '/System/Library/Fonts/PingFang.ttc'),
             ('/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc',
              '/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc')]
    return next((p for p in fonts if all(Path(f).is_file() for f in p)), None)


def comparison(groups, *, compact=False):
    # Different subsets can make two pass rates look comparable when they aren't.
    pair = _fonts()
    if not pair or not 1 <= len(groups) <= 10 or any(
            not g['paired'] or g['human'] != g['paired'] or g['judge'] != g['paired'] for g in groups):
        return None
    from PIL import Image, ImageDraw, ImageFont
    if compact:
        # Large type at a 400 px viewport; agreement stays in native numeric tables.
        face = ImageFont.truetype(pair[1],38)
        if any(face.getlength(g['name'])>237 or g['paired']>999 for g in groups):
            return None
        im = Image.new('RGB',(1120,120+166*len(groups)),'white')
        d = ImageDraw.Draw(im)
        for i,(key,label,ink) in enumerate([('human','人工达标','#305AC3'),('judge','机评达标','#087D71')]):
            x = 270+292*i
            d.rounded_rectangle((x,32,x+36,64),6,fill=ink)
            d.text((x+57,48),label,fill='#163147',font=face,anchor='lm')
            for j,g in enumerate(groups):
                y=154+166*j+59*i
                if i==0:
                    d.line((6,y-53,1114,y-53), fill='#E0E7EF',width=2)
                    d.text((8,y+29),g['name'],fill='#163147',font=face,anchor='lm')
                a,b=g[key+'_pass'],g[key]
                d.rounded_rectangle((270,y-16,874,y+16),6,fill='#E8EEF5')
                if a:
                    d.rounded_rectangle((270,y-16,270+round(604*a/b),y+16),6,fill=ink)
                d.text((988,y),f'{a}/{b}',fill=ink,font=face,anchor='mm')
        return im
    font = ImageFont.truetype(pair[0], 28)
    bold = ImageFont.truetype(pair[1], 32)
    if any(bold.getlength(g['name']) > 276 or g['paired'] > 9999 for g in groups):
        return None

    ink, muted, grid = '#162F47', '#516479', '#E3EBF3'
    blue, teal = '#305AC3', '#087D71'
    image = Image.new('RGB', (1560, 120 + 148 * len(groups)), 'white')
    draw = ImageDraw.Draw(image)

    def label(x, y, text, face=font, color=muted, anchor='lm'):
        draw.text((x, y), text, font=face, fill=color, anchor=anchor)

    label(32, 50, '专项', bold, ink)
    for x, title, color in [(335, '人工达标', blue), (555, '机评达标', teal)]:
        draw.rounded_rectangle((x, 39, x+34, 59), 5, fill=color)
        label(x+46, 50, title, font, ink)
    label(1120, 50, '达标数 / 有效数', anchor='mm')
    label(1396, 50, '等级一致', anchor='mm')
    for i, g in enumerate(groups):
        y = 172 + 148*i
        draw.line((20, y-74, 1540, y-74), fill=grid, width=2)
        label(32, y, g['name'], bold, ink)
        for side, dy, color in [('human', -25, blue), ('judge', 25, teal)]:
            a, b = g[side+'_pass'], g[side]
            box = (335, y+dy-13, 985, y+dy+13)
            draw.rounded_rectangle(box, 5, fill=grid)
            if a:
                draw.rounded_rectangle((335, box[1], 335+max(1, round(650*a/b)), box[3]), 5, fill=color)
            label(1120, y+dy, f'{a}/{b}', bold, color, 'mm')
        label(1396, y, f"{g['agree']}/{g['paired']}", bold, ink, 'mm')
    draw.line((20, image.height-22, 1540, image.height-22), fill=grid, width=2)
    return image


def pair_map(records):
    """One tile per item; a disagreement is not a confirmed product failure."""
    fonts = _fonts()
    if not fonts or not 1 <= len(records) <= 20 or any(None in (r['human'],r['judge']) for r in records):
        return None
    from PIL import Image, ImageDraw, ImageFont
    from itertools import groupby
    regular = ImageFont.truetype(fonts[0], 32)
    bold = ImageFont.truetype(fonts[1], 40)
    rows = []
    for name, items in groupby(records, key=lambda r:r['name']):
        if regular.getlength(name) > 202:
            return None
        items = list(items)
        rows.extend((name,items[i:i+5]) for i in range(0,len(items),5))
    if len(rows)>6:
        return None
    colors = {'正常对照':('#E6F5F1','#0A6556','同分达标'),
              '评分分歧':('#FFF1D7','#924309','等级分歧'),
              '产品问题候选':('#FDE9EC','#A22D43','同分未达标')}
    im = Image.new('RGB',(1200,156+len(rows)*152),'white')
    draw = ImageDraw.Draw(im)
    for i,(_,ink,label) in enumerate(colors.values()):
        x=240+319*i
        draw.rounded_rectangle((x,27,x+26,53),6,fill=ink)
        draw.text((x+39,40),label,font=regular,fill=ink,anchor='lm')
    for i,(name,items) in enumerate(rows):
        y=85+152*i
        draw.text((10,y+68),name,font=regular,fill='#1B3346',anchor='lm')
        for j,r in enumerate(items):
            x=230+j*194
            bg,ink,_=colors[r['kind']]
            draw.rounded_rectangle((x,y,x+180,y+136),15,fill=bg)
            draw.text((x+90,y+37),r['code'],font=regular,fill=ink,anchor='mm')
            draw.text((x+90,y+92),f"{r['human']} / {r['judge']}",font=bold,fill=ink,anchor='mm')
    draw.text((1182,im.height-34),'分数顺序：人工 / 机评',font=regular,anchor='rm',fill='#516479')
    return im
