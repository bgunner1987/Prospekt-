"""Shared variant CSV for live and completed recognition runs."""
import io,csv
from pathlib import Path

def literal(value):
    value=str(value)
    return "'"+value if value.lstrip().startswith(('=','+','-','@')) else value


def write_csv(state,report):
    stream=io.StringIO(newline='');w=csv.writer(stream,delimiter=';')
    w.writerow(['Händler','PDF-Seite','Artikelgruppe','Variante','Merkmale','Angebot EUR','App EUR','UVP EUR','Bonus EUR','Ungeklärt EUR','Ab-Preis der Gruppe EUR','Status','Varianten-ID','Beleg-IDs'])
    def money(v):return '' if v is None else format(v/100,'.2f').replace('.',',')
    def values(items):return ' | '.join(money(v['value_cents']) for v in items)
    for page in report['pages']:
        emitted=set()
        for row in page['rows']:
            group=row.get('variant_group')
            if group:
                for v in group['variants']:
                    emitted.update(v['sale_price_ids']+v['reference_price_ids'])
                    w.writerow([page['retailer'],page['printed_page'],literal(group['product_title']),literal(v['label']),
                                literal(' | '.join(a['display'] for a in v['attributes'])),money(v['sale_price_cents']),'',money(v['reference_price_cents']),'','',
                                values(group['starting_prices']),v['status'],v['id'],' | '.join(v['sale_price_ids']+v['reference_price_ids'])])
                emitted.update(x['price_id'] for x in group['starting_prices'])
            else:
                emitted.update(row.get('price_ids',[]))
                w.writerow([page['retailer'],page['printed_page'],literal(row['text']),'','',values(row.get('without_app',[])),values(row.get('with_app',[])),
                            values(row.get('reference',[])),values(row.get('bonus',[])),values(row.get('unclear',[])),'',row.get('status',''),'', ' | '.join(row.get('price_ids',[]))])
        for p in page['prices']:
            if p['id'] in emitted or p.get('duplicate_of') or p['role'] in ('unit_price','deposit','other'):continue
            vals=['','','','','']
            key={'sale_price':0,'app_price':1,'old_price':2,'bonus':3}.get(p['role'],4)
            vals[key]=money(p['value_cents'])
            w.writerow([page['retailer'],page['printed_page'],'Betrag noch ohne eindeutige Artikelvariante','','',*vals,'',p['status'],'',p['id']])
    temp=Path(state)/'preisuebersicht.csv.tmp';temp.write_bytes(b'\xef\xbb\xbf'+stream.getvalue().encode());temp.replace(Path(state)/'preisuebersicht.csv')

