import { Plus, X } from 'lucide-react';
import type { FormField } from './types';

type Item=Record<string,string>;
const MAX_TOTAL=999999999999;
const money=new Intl.NumberFormat('ko-KR');
function read(value:string):Item[] {
  if(!value)return [];
  try {
    const result:unknown=JSON.parse(value);
    return Array.isArray(result)&&result.every(row=>row&&typeof row==='object'&&!Array.isArray(row)&&Object.values(row).every(cell=>typeof cell==='string'))?result as Item[]:[];
  } catch { return []; }
}

export default function BusinessLineItems({field,value,onChange,disabled,readOnly}:{field:FormField;value:string;onChange:(value:string)=>void;disabled:boolean;readOnly:boolean}) {
  const rows=read(value),columns=field.columns??[];
  const amounts=rows.map(row=>{
    if(!/^[0-9]+$/.test(row.quantity??'')||!/^[0-9]+$/.test(row.unit_price??''))return null;
    const quantity=Number(row.quantity),price=Number(row.unit_price),amount=quantity*price;
    return Number.isSafeInteger(quantity)&&quantity>=1&&quantity<=1000000&&Number.isSafeInteger(price)&&price<=MAX_TOTAL&&Number.isSafeInteger(amount)&&amount<=MAX_TOTAL?amount:null;
  });
  const sum=amounts.every(amount=>amount!==null)?amounts.reduce<number>((total,amount)=>total+(amount??0),0):null;
  const validTotal=sum!==null&&sum<=MAX_TOTAL;
  function update(index:number,key:string,cell:string){onChange(JSON.stringify(rows.map((row,i)=>i===index?{...row,[key]:cell}:row)));}
  return <div className="bw-line-items" role="group" aria-label={field.label+' 표'}>
    <div className="bw-items-scroll"><table><thead><tr><th scope="col">번호</th>{columns.map(column=><th key={column.key} scope="col">{column.label}</th>)}<th scope="col">금액(원)</th>{!readOnly&&<th scope="col">행 관리</th>}</tr></thead>
      <tbody>{rows.map((row,index)=><tr key={index}><td>{index+1}</td>{columns.map(column=><td key={column.key}>{readOnly?<span>{row[column.key]||'기재 없음'}</span>:<input aria-label={`${index+1}행 ${column.label}`} type={column.type==='text'?'text':'number'} required={column.required!==false} maxLength={column.max_length??24} step={1} min={column.type==='quantity'?1:0} max={column.type==='quantity'?1000000:column.type==='money'?MAX_TOTAL:undefined} disabled={disabled} value={row[column.key]??''} onChange={event=>update(index,column.key,event.target.value)}/>}</td>)}
        <td className="bw-item-amount">{amounts[index]===null?'확인 필요':money.format(amounts[index]??0)}</td>{!readOnly&&<td><button type="button" className="bw-quiet" aria-label={`${index+1}행 삭제`} disabled={disabled} onClick={()=>onChange(JSON.stringify(rows.filter((_,i)=>i!==index)))}><X size={15}/></button></td>}</tr>)}</tbody></table>
      {!rows.length&&<p className="bw-hint">내역을 추가해 품목과 수량·단가를 입력하세요.</p>}
    </div>
    <div className="bw-item-tools">{!readOnly&&<button type="button" className="bw-secondary" disabled={disabled||rows.length>=(field.max_rows??20)} onClick={()=>onChange(JSON.stringify([...rows,Object.fromEntries(columns.map(column=>[column.key,column.type==='quantity'?'1':'']))]))}><Plus size={15}/>내역 추가</button>}<strong aria-live="polite">합계 {validTotal?money.format(sum??0)+'원':'수량·단가 확인'}</strong></div>
    <p className="bw-hint">수량 × 단가를 합산합니다. 세금·지급 한도·정산 가능 여부는 별도 확인 대상입니다. 최대 {field.max_rows??20}행.</p>
  </div>;
}
