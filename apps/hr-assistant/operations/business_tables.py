"""Strict line items and integer KRW totals. No generated scripts are executed."""
import json
import re

from fastapi import HTTPException

MAX_TOTAL=999999999999
SENSITIVE=re.compile(r'\b\d{6}[- ]?[1-4]\d{6}\b|sk-[A-Za-z0-9_-]{12,}')


def line_items(field,value,complete=False):
    def invalid():raise HTTPException(422,field['label']+'의 행·수량·단가와 입력 내용을 확인해 주세요.')
    try:rows=json.loads(value) if value else []
    except (ValueError,TypeError):invalid()
    if not isinstance(rows,list) or len(rows)>field['max_rows'] or complete and not rows:invalid()
    columns={column['key']:column for column in field['columns']}
    clean=[];total=0;amounts=[]
    for row in rows:
        if not isinstance(row,dict) or set(row)-set(columns):invalid()
        result={}
        for key,column in columns.items():
            cell=row.get(key,'')
            if not isinstance(cell,str):invalid()
            cell=cell.strip()
            if len(cell)>column.get('max_length',24) or any(ord(c)<32 for c in cell) or SENSITIVE.search(cell):invalid()
            if complete and column.get('required',True) and not cell:invalid()
            if cell and column['type'] in {'quantity','money'}:
                if not re.fullmatch(r'[0-9]+',cell):invalid()
                number=int(cell)
                if column['type']=='quantity' and not 1<=number<=1000000:invalid()
                if column['type']=='money' and number>MAX_TOTAL:invalid()
                cell=str(number)
            result[key]=cell
        amount=int(result.get('quantity') or '0')*int(result.get('unit_price') or '0')
        total+=amount
        if total>MAX_TOTAL:invalid()
        clean.append(result);amounts.append(amount)
    return clean,amounts,total


def canonical_items(field,value,complete=False):
    rows,_,_=line_items(field,value,complete)
    return json.dumps(rows,ensure_ascii=False,separators=(',',':')) if rows else ''
