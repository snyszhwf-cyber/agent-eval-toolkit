"""Native Feishu blocks shared by short and detailed reports."""
from xml.etree import ElementTree as ET


def block(parent, tag, text=None, **attrs):
    node = ET.SubElement(parent, tag, attrs)
    if text is not None:
        node.text = str(text)
    return node


def line(parent, title, body):
    node = block(parent, 'p')
    block(node, 'b', title).tail = body


def table(parent, headers, widths, rows, center=(), highlights=()):
    node = block(parent, 'table')
    cols = block(node, 'colgroup')
    for w in widths:
        block(cols, 'col', width=str(w))
    body = block(node, 'thead')
    for i, values in enumerate([headers, *rows]):
        if i == 1:
            body = block(node, 'tbody')
        tr = block(body, 'tr')
        for j, value in enumerate(values):
            cell = block(tr, 'td' if i else 'th', **{'vertical-align':'middle'})
            if not i or (i,j) in highlights:
                cell.set('background-color', 'light-gray' if not i else 'light-orange')
            # Tuples are separate paragraphs, not untrusted inline XML.
            for k, part in enumerate(value if isinstance(value, tuple) else (value,)):
                p = block(cell, 'p', align='center' if j in center else 'left')
                if not i or (isinstance(value, tuple) and k == 0):
                    p = block(p, 'b')
                p.text = str(part)
