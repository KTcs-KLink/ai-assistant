import { useEffect, useState } from 'react';
import { API } from './types';

// Fetch with the same session as the editor. The browser's PDF viewer may
// request an embedded PDF without the editor's SameSite session cookie.
export default function BusinessPdfPreview({id,revision}:{id:string;revision:number}) {
  const [preview,setPreview]=useState<{url:string;error:string}>({url:'',error:''});
  useEffect(()=>{
    const abort=new AbortController();
    let objectUrl='';
    void (async()=>{
      try {
        const response=await fetch(`${API}/documents/${id}/pdf?revision=${revision}`,{
          credentials:'include',cache:'no-store',signal:abort.signal,
        });
        if(!response.ok)throw new Error(response.status===401?'시연 접속이 만료되었습니다. 화면을 새로고침해 주세요.':'PDF를 불러오지 못했습니다. 잠시 후 다시 열어 주세요.');
        const pdf=await response.blob();
        if(!pdf.type.startsWith('application/pdf'))throw new Error('PDF 응답을 확인하지 못했습니다.');
        if(abort.signal.aborted)return;
        objectUrl=URL.createObjectURL(pdf);
        setPreview({url:objectUrl,error:''});
      } catch(error) {
        if(!abort.signal.aborted)setPreview({url:'',error:error instanceof Error?error.message:'PDF를 불러오지 못했습니다.'});
      }
    })();
    return ()=>{abort.abort();if(objectUrl)URL.revokeObjectURL(objectUrl);};
  },[id,revision]);
  return preview.error?<p role="alert" className="bw-error">{preview.error}</p>:preview.url?
    <iframe title="작성한 업무 서식 PDF" src={preview.url}/>:
    <p role="status">서식 PDF를 준비하고 있습니다.</p>;
}
