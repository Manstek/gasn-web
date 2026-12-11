from pathlib import Path
import re
import json
from PIL import Image
from docx import Document
from docx.shared import Inches, Pt, RGBColor
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_TAB_ALIGNMENT, WD_TAB_LEADER
from docx.enum.table import WD_TABLE_ALIGNMENT, WD_CELL_VERTICAL_ALIGNMENT
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.opc.constants import RELATIONSHIP_TYPE as RT

root = Path(__file__).resolve().parents[2]
out = root.parent / 'Документация ГАСН'
out.mkdir(exist_ok=True)
assets = root
source=(root/'USER_GUIDE.md').read_text(encoding='utf-8')
screenshots = json.loads((Path(__file__).parent / 'screenshots.json').read_text(encoding='utf-8'))
doc=Document()
bookmark_id = 0


def bookmark(paragraph, name):
    global bookmark_id
    bookmark_id += 1
    start = OxmlElement('w:bookmarkStart')
    start.set(qn('w:id'), str(bookmark_id))
    start.set(qn('w:name'), name)
    end = OxmlElement('w:bookmarkEnd')
    end.set(qn('w:id'), str(bookmark_id))
    paragraph._p.append(start)
    paragraph._p.append(end)


def internal_link(paragraph, text, anchor):
    link = OxmlElement('w:hyperlink')
    link.set(qn('w:anchor'), anchor)
    link.set(qn('w:history'), '1')
    run = OxmlElement('w:r')
    properties = OxmlElement('w:rPr')
    color = OxmlElement('w:color'); color.set(qn('w:val'), '0563C1')
    underline = OxmlElement('w:u'); underline.set(qn('w:val'), 'single')
    properties.extend([color, underline]); run.append(properties)
    value = OxmlElement('w:t'); value.text = text; run.append(value)
    link.append(run); paragraph._p.append(link)

sec=doc.sections[0]
sec.page_width=Inches(8.5); sec.page_height=Inches(11)
sec.top_margin=sec.bottom_margin=sec.left_margin=sec.right_margin=Inches(1)
sec.header_distance=sec.footer_distance=Inches(.45)
for name in ['Normal','Title','Heading 1','Heading 2','List Bullet','List Number','Caption','Header','Footer']:
    st=doc.styles[name]; st.font.name='Times New Roman'; st.font.size=Pt(12); st.font.color.rgb=RGBColor(0,0,0)
    rf=st.element.get_or_add_rPr().get_or_add_rFonts()
    for key in ['asciiTheme','hAnsiTheme','eastAsiaTheme','cstheme']:
        rf.attrib.pop(qn('w:'+key),None)
    for key in ['ascii','hAnsi','eastAsia','cs']: rf.set(qn('w:'+key),'Times New Roman')
    st.paragraph_format.line_spacing=1.1
    st.paragraph_format.space_before=Pt(0); st.paragraph_format.space_after=Pt(6)
for name in ['Heading 1','Heading 2']:
    doc.styles[name].font.size=Pt(15 if name=='Heading 1' else 12)
    doc.styles[name].font.bold=True
    doc.styles[name].paragraph_format.keep_with_next=True
    doc.styles[name].paragraph_format.space_before=Pt(12)
for border in doc.styles['Title'].element.xpath('./w:pPr/w:pBdr/w:bottom'): border.set(qn('w:val'),'nil')
doc.styles['Title'].font.size=Pt(18); doc.styles['Title'].font.bold=True
for name in ['Caption','Header','Footer']: doc.styles[name].font.size=Pt(10)
header=sec.header.paragraphs[0]; header.text='ГАСН. Руководство пользователя'; header.style='Header'
footer=sec.footer.paragraphs[0]; footer.alignment=WD_ALIGN_PARAGRAPH.CENTER
internal_link(footer, 'К содержанию', 'GuideContents')
footer.add_run('    ')
footer.add_run('Редакция 10.12.2026    ')
fld=OxmlElement('w:fldSimple'); fld.set(qn('w:instr'),'PAGE'); footer._p.append(fld)
numbering=doc.part.numbering_part.element
abstract=OxmlElement('w:abstractNum'); abstract.set(qn('w:abstractNumId'),'90')
lvl=OxmlElement('w:lvl'); lvl.set(qn('w:ilvl'),'0')
for tag,val in [('start','1'),('numFmt','decimal'),('lvlText','%1.'),('lvlJc','left')]:
    e=OxmlElement('w:'+tag); e.set(qn('w:val'),val); lvl.append(e)
ppr=OxmlElement('w:pPr'); ind=OxmlElement('w:ind'); ind.set(qn('w:left'),'360'); ind.set(qn('w:hanging'),'360'); ppr.append(ind); lvl.append(ppr)
abstract.append(lvl); numbering.insert(0,abstract)
from copy import deepcopy
bullet=deepcopy(abstract); bullet.set(qn('w:abstractNumId'),'91'); bl=bullet.find(qn('w:lvl')); bl.find(qn('w:numFmt')).set(qn('w:val'),'bullet'); bl.find(qn('w:lvlText')).set(qn('w:val'),'–'); numbering.insert(0,bullet)
bn=OxmlElement('w:num'); bn.set(qn('w:numId'),'900'); ba=OxmlElement('w:abstractNumId'); ba.set(qn('w:val'),'91'); bn.append(ba); numbering.append(bn)
num_id=100

def start_list():
    global num_id
    num_id+=1
    e=OxmlElement('w:num'); e.set(qn('w:numId'),str(num_id)); aid=OxmlElement('w:abstractNumId'); aid.set(qn('w:val'),'90'); e.append(aid); override=OxmlElement('w:lvlOverride'); override.set(qn('w:ilvl'),'0'); start=OxmlElement('w:startOverride'); start.set(qn('w:val'),'1'); override.append(start); e.append(override); numbering.append(e)

def number(text,new=False):
    if new: start_list()
    p=doc.add_paragraph(text)
    pr=p._p.get_or_add_pPr(); n=OxmlElement('w:numPr')
    for tag,val in [('ilvl','0'),('numId',str(num_id))]:
        c=OxmlElement('w:'+tag); c.set(qn('w:val'),val); n.append(c)
    pr.append(n)


def add_linked_paragraph(text):
    """Keep ordinary prose intact and make the deployed URLs clickable in Word."""
    p = doc.add_paragraph()
    for token in re.split(r'(https?://[^\s]+)', text):
        if not token.startswith(('https://', 'http://')):
            p.add_run(token)
            continue
        url = token.rstrip('.,;')
        link = OxmlElement('w:hyperlink')
        link.set(qn('r:id'), p.part.relate_to(url, RT.HYPERLINK, is_external=True))
        run = OxmlElement('w:r')
        properties = OxmlElement('w:rPr')
        color = OxmlElement('w:color'); color.set(qn('w:val'), '0563C1')
        underline = OxmlElement('w:u'); underline.set(qn('w:val'), 'single')
        properties.extend([color, underline]); run.append(properties)
        value = OxmlElement('w:t'); value.text = url; run.append(value)
        link.append(run); p._p.append(link)
        if len(url) != len(token):
            p.add_run(token[len(url):])
    return p

lines=source.splitlines(); i=0; in_contents=False
while i<len(lines):
    s=lines[i].strip(); i+=1
    if not s: continue
    if s.startswith('# '):
        doc.add_paragraph(s[2:],'Title'); continue
    if s.startswith('## '):
        in_contents=False
        p=doc.add_paragraph(s[3:],'Heading 1')
        section_number = re.match(r'## (\d+)\.', s).group(1)
        bookmark(p, f'GuideSection{section_number}')
        if not s.startswith('## 1.'):
            p.paragraph_format.page_break_before=True
        continue
    if s.startswith('### '):
        doc.add_paragraph(s[4:], 'Heading 2'); continue
    if s.startswith('!['):
        m=re.match(r'!\[(.*?)\]\((.*?)\)',s)
        pic=doc.add_paragraph(); pic.alignment=WD_ALIGN_PARAGRAPH.CENTER
        pic.paragraph_format.keep_with_next=True
        path = assets / m[2]
        settings = screenshots.get(path.name, {})
        width = settings.get('width', 6.1 if 'photo-upload' in m[2] else 4.0)
        crop = settings.get('crop')
        if crop:
            # Keep the original browser capture; Word shows the relevant form area.
            with Image.open(path) as image:
                source_width, source_height = image.size
            x, y, w, h = (crop[key] for key in ('x', 'y', 'width', 'height'))
            if min(x, y) < 0 or x + w > source_width or y + h > source_height:
                raise ValueError(f'Crop exceeds screenshot: {path.name}')
            picture = pic.add_run().add_picture(str(path), width=Inches(width), height=Inches(width*h/w))
            fill = picture._inline.xpath('.//pic:blipFill')[0]
            rect = OxmlElement('a:srcRect')
            for key, value in {'l':x/source_width, 't':y/source_height,
                               'r':(source_width-x-w)/source_width,
                               'b':(source_height-y-h)/source_height}.items():
                rect.set(key, str(round(value*100000)))
            fill.insert(1, rect)
        else:
            pic.add_run().add_picture(str(path), width=Inches(width))
        cap=doc.add_paragraph(m[1]+'. Данные вымышленные.','Caption'); cap.alignment=WD_ALIGN_PARAGRAPH.CENTER
        continue
    if s.startswith('|'):
        rows=[s]
        while i<len(lines) and lines[i].strip().startswith('|'):
            rows.append(lines[i].strip()); i+=1
        values=[[c.strip() for c in r.strip('|').split('|')] for r in rows]
        values=[r for r in values if not all(re.fullmatch(r'[:\- ]+',c) for c in r)]
        t=doc.add_table(rows=0,cols=len(values[0])); t.alignment=WD_TABLE_ALIGNMENT.CENTER; t.autofit=False
        widths=[2.15,4.35]
        for c,w in zip(t.columns,widths): c.width=Inches(w)
        for ri,row in enumerate(values):
            cells=t.add_row().cells
            for ci,(cell,text) in enumerate(zip(cells,row)):
                cell.width=Inches(widths[ci]); cell.vertical_alignment=WD_CELL_VERTICAL_ALIGNMENT.TOP
                cell.text=text
                for p in cell.paragraphs:
                    p.paragraph_format.space_after=Pt(4); p.paragraph_format.space_before=Pt(3)
                    for run in p.runs: run.font.name='Times New Roman'; run.font.size=Pt(11); run.bold=(ri==0)
                pr=cell._tc.get_or_add_tcPr()
                borders=OxmlElement('w:tcBorders')
                for edge in ['top','left','bottom','right']:
                    e=OxmlElement('w:'+edge); e.set(qn('w:val'),'single'); e.set(qn('w:sz'),'4'); e.set(qn('w:color'),'D9D9D9'); borders.append(e)
                pr.append(borders)
                if ri==0:
                    sh=OxmlElement('w:shd'); sh.set(qn('w:fill'),'EDEDED'); pr.append(sh)
            rowpr=t.rows[-1]._tr.get_or_add_trPr(); ns=OxmlElement('w:cantSplit'); rowpr.append(ns)
            if ri==0:
                repeat=OxmlElement('w:tblHeader'); rowpr.append(repeat)
        continue
    if s=='Содержание':
        in_contents=True
        p = doc.add_paragraph(s, 'Heading 2')
        bookmark(p, 'GuideContents')
        p = doc.add_paragraph('Выберите раздел для перехода. В Word обычно требуется Ctrl + щелчок. Ссылка «К содержанию» внизу каждой страницы возвращает к этому списку.')
        p.paragraph_format.keep_with_next = True
        continue
    if in_contents and re.match(r'^\d+\. ',s):
        p=doc.add_paragraph(); p.paragraph_format.space_after=Pt(0); p.paragraph_format.line_spacing=1.0
        anchor = 'GuideSection' + s.split('.', 1)[0]
        internal_link(p, s, anchor)
        p.paragraph_format.tab_stops.add_tab_stop(Inches(6.5), WD_TAB_ALIGNMENT.RIGHT, WD_TAB_LEADER.DOTS)
        p.add_run('\t')
        field = OxmlElement('w:fldSimple')
        field.set(qn('w:instr'), f'PAGEREF {anchor} \\h')
        p._p.append(field)
        p.paragraph_format.keep_with_next = not s.startswith('13.')
        continue
    if re.match(r'^\d+\. ',s):
        n,text=s.split('. ',1)
        number(text,new=n=='1')
        # Native numbering is preserved; only URL-bearing steps need links.
        if 'https://' in text:
            numbered = doc.paragraphs[-1]
            linked = add_linked_paragraph(text)
            for child in list(linked._p):
                if child.tag != qn('w:pPr'):
                    numbered._p.append(child)
            for run in list(numbered._p.findall(qn('w:r')))[:1]:
                numbered._p.remove(run)
            linked._p.getparent().remove(linked._p)
        continue
    if s.startswith('- '):
        p=doc.add_paragraph(s[2:]); pr=p._p.get_or_add_pPr(); n=OxmlElement('w:numPr'); ni=OxmlElement('w:numId'); ni.set(qn('w:val'),'900'); n.append(ni); pr.append(n); continue
    # Короткие названия процедур становятся подзаголовками, не теряются в тексте.
    if len(s)<65 and not s.endswith(('.',':')) and not s.startswith('Для инспекторов'):
        doc.add_paragraph(s,'Heading 2')
    else:
        add_linked_paragraph(s)
props=doc.core_properties; props.title='ГАСН. Руководство пользователя'; props.subject='Рабочее место инспектора и администрирование доступа'; props.author=''; props.last_modified_by=''; props.comments=''; props.keywords='ГАСН, руководство пользователя, администратор'
compact=False
for paragraph in doc.paragraphs:
    if paragraph.style.name=='Heading 1': compact=paragraph.text.startswith('7.')
    elif compact: paragraph.paragraph_format.space_after=Pt(3)
file=out/'ГАСН — руководство пользователя.docx'; doc.save(file)
print(file)
print('Words:',len(source.split()),'sections:',len(re.findall(r'^## ',source,re.M)))
