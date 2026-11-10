"""Render source-page evidence for human/model visual review, without approving it."""
import json
import math

import fitz
from PIL import Image, ImageDraw, ImageFont

from asr_reference_ingest import ROOT, dump, sha
from asr_candidate_dates_v24 import PUB, compact, checked_sources

VISUAL=ROOT/'data_research/asr_v24/visual'


def locate(page,quote):
    chars=[];rectangles=[]
    for block in page.get_text('dict')['blocks']:
        for line in block.get('lines',[]):
            for span in line['spans']:
                text,_=compact(span['text'])
                chars.extend(text);rectangles.extend([fitz.Rect(span['bbox'])]*len(text))
    needle,_=compact(quote);hay=''.join(chars);index=hay.find(needle)
    if index<0:raise ValueError('Quote cannot be located in rendered PDF: '+needle[:100])
    rect=fitz.Rect(rectangles[index])
    for r in rectangles[index:index+len(needle)]:rect|=r
    return rect


def manual_quotes(event,document,pages,parsed):
    """Only three explicitly recorded layout exceptions; still unreviewed."""
    code=event['symbol'];quotes=[q for q in parsed['quotes'] if q['kind']=='issuer'][:1]
    quotes += [q for q in parsed['quotes'] if q['kind']=='record_date' and q['value']==event['expected_record_date']][:1]
    if code=='sh600623':
        t=pages[0];start=t.index('● 除息日');end=t.index('● 现金红利发放日',start)
        quotes.append(dict(page=1,kind='manual_common_ex_date',quote=t[start:end],value='2015-05-12'))
        pair=dict(record_date='2015-05-11',ex_date='2015-05-12')
    elif code in ['sz002010','sz002140']:
        t=pages[0];start=t.rindex('本次权益分派');end=pages[1].index('。')+1
        quotes += [dict(page=1,kind='manual_split_ex_date_start',quote=t[start:]),
            dict(page=2,kind='manual_split_ex_date_continuation',quote=pages[1][:end])]
        pair=dict(record_date='2016-07-15',ex_date='2016-07-18') if code=='sz002010' else dict(record_date='2013-06-05',ex_date='2013-06-06')
    else:raise ValueError('Unregistered manual layout exception')
    return quotes,pair


def render_pack():
    checked_sources();VISUAL.mkdir(parents=True,exist_ok=True)
    events=json.loads((PUB/'parsed_events.json').read_text())
    parsed={d['announcement_id']:d for d in json.loads((PUB/'parsed_documents.json').read_text())}
    docs={d['announcement_id']:d for d in json.loads((PUB/'documents_revised.json').read_text())}
    font=ImageFont.truetype('/System/Library/Fonts/Menlo.ttc',16)
    manifests=[];cards=[];page_cache={}
    for index,event in enumerate(events):
        options=[parsed[i] for i in event['paired_document_ids'] if parsed[i].get('source_role')=='IMPLEMENTATION']
        chosen=min(options,key=lambda p:max(q['page'] for q in p['quotes'] if q['kind'] in ['record_date','ex_date','a_share_date_table'])) if options else parsed[event['document_ids'][0]]
        d=docs[chosen['announcement_id']];pages=json.loads((ROOT/d['text_file']).read_text())['pages']
        if options:
            pair=chosen['pair_candidate'];quotes=[q for q in chosen['quotes'] if q['kind']=='issuer' and q['code']==event['symbol'][2:]][:1]
            tables=[q for q in chosen['quotes'] if q['kind']=='a_share_date_table' and q['record_date']==pair['record_date'] and q['ex_date']==pair['ex_date']]
            if tables:quotes+=tables[:1]
            else:
                quotes += [q for q in chosen['quotes'] if q['kind']=='record_date' and q['value']==pair['record_date']][:1]
                quotes += [q for q in chosen['quotes'] if q['kind']=='ex_date' and q['value']==pair['ex_date']][:1]
        else:quotes,pair=manual_quotes(event,d,pages,chosen)
        pdf=fitz.open(ROOT/d['file']);regions={};missing=[]
        for q in quotes:
            page=pdf[q['page']-1]
            try:rect=locate(page,q['quote'])
            except ValueError as exc:missing.append(str(exc));continue
            # Show surrounding lines as well as the exact match, at full page width.
            pad_top=10 if q['kind']=='issuer' else 25
            pad_bottom=70 if q['kind']=='issuer' else 22
            rect=fitz.Rect(15,max(0,rect.y0-pad_top),page.rect.width-15,min(page.rect.height,rect.y1+pad_bottom))
            if q['page'] in regions:regions[q['page']]|=rect
            else:regions[q['page']]=rect
        blocks=[];rendered=[]
        for n,rect in sorted(regions.items()):
            key=(d['sha256'],n);page=pdf[n-1]
            if key not in page_cache:
                path=VISUAL/(d['announcement_id']+'_p'+str(n)+'.png')
                page.get_pixmap(matrix=fitz.Matrix(1.5,1.5),alpha=False).save(path)
                page_cache[key]=dict(page=n,file=str(path.relative_to(ROOT)),sha256=sha(path),source_file=d['file'],source_sha256=d['sha256'])
            rendered.append(page_cache[key]);image=Image.open(ROOT/page_cache[key]['file']).convert('RGB')
            blocks.append(image.crop(tuple(int(v*1.5) for v in rect)))
        width=max([900]+[b.width for b in blocks]);height=52+sum(b.height+20 for b in blocks)
        card=Image.new('RGB',(width,height),'white');draw=ImageDraw.Draw(card)
        draw.text((12,5),f"{index:03d} {event['symbol']} doc={d['announcement_id']} pub={d['published_date']}",font=font,fill='black')
        draw.text((12,27),f"CANDIDATE record={pair['record_date']} ex={pair['ex_date']} - dates only",font=font,fill='black')
        y=52
        for block,r in zip(blocks,rendered):
            draw.text((12,y),f"SOURCE PAGE {r['page']}",font=font,fill='#555555');y+=20
            card.paste(block,(0,y));y+=block.height
        path=VISUAL/(f'card_{index:03d}.png');card.save(path);cards.append(card)
        manifests.append(dict(index=index,symbol=event['symbol'],ex_date=event['ex_date'],record_date=pair['record_date'],
            source_id=d['announcement_id'],source_file=d['file'],source_sha256=d['sha256'],published_date=d['published_date'],
            method='PARSED_PAIR' if options else 'MANUAL_LAYOUT_CANDIDATE',quotes=quotes,full_pages=rendered,
            card_file=str(path.relative_to(ROOT)),card_sha256=sha(path),render_errors=missing,visual_reviewed=False,terms_primary_verified=False))
    sheets=[]
    for start in range(0,len(cards),6):
        group=cards[start:start+6];width=max(c.width for c in group);height=sum(c.height+12 for c in group)
        sheet=Image.new('RGB',(width,height),'#cccccc');y=0
        for c in group:sheet.paste(c,(0,y));y+=c.height+12
        path=VISUAL/(f'sheet_{start//6:02d}.png');sheet.save(path)
        row=dict(index=start//6,file=str(path.relative_to(ROOT)),sha256=sha(path),card_indices=list(range(start,min(start+6,len(cards)))))
        sheets.append(row)
        for i in row['card_indices']:manifests[i]['sheet_index']=row['index']
    dump(PUB/'visual_pack.json',dict(cards=manifests,sheets=sheets,visual_reviewed=False))
    print(dict(events=len(manifests),sheets=len(sheets),full_pages=len(page_cache),render_errors=[(m['index'],m['render_errors']) for m in manifests if m['render_errors']]))


def render_chains():
    """Full relevant pages for supplemental identity/correction review, no approval."""
    checked_sources()
    docs={d['announcement_id']:d for d in json.loads((PUB/'documents_revised.json').read_text())}
    selection={'1208019389':[1,2,3], '1201095216':[1], '1201112949':[1,2],
        '1225466697':[1,2], '1223625448':[1,2]}
    result=[]
    for aid,pages in selection.items():
        d=docs[aid];pdf=fitz.open(ROOT/d['file']);images=[];refs=[]
        for number in pages:
            path=VISUAL/(f'chain_{aid}_p{number}.png')
            pdf[number-1].get_pixmap(matrix=fitz.Matrix(1.2,1.2),alpha=False).save(path)
            images.append(Image.open(path).convert('RGB'))
            refs.append(dict(page=number,file=str(path.relative_to(ROOT)),sha256=sha(path)))
        sheet=Image.new('RGB',(max(i.width for i in images),sum(i.height for i in images)), 'white');y=0
        for img in images:sheet.paste(img,(0,y));y+=img.height
        path=VISUAL/(f'chain_{aid}.png');sheet.save(path)
        result.append(dict(announcement_id=aid,source_file=d['file'],source_sha256=d['sha256'],pages=refs,
            sheet_file=str(path.relative_to(ROOT)),sheet_sha256=sha(path),visual_reviewed=False))
    dump(PUB/'chain_visual_pack.json',result)


if __name__=='__main__':render_pack()
