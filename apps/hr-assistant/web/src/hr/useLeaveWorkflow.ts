import {useEffect,useState} from 'react';
import {request} from './api';
import {WORK} from './employeeWork';

export function useLeaveWorkflow<T>(itemId: string, revision: number, route: 'execution'|'journey',
  check: (value: T) => T, continues: (value: T) => boolean) {
  const [value,setValue] = useState<T|null>(null);
  const [error,setError] = useState('');
  const [loading,setLoading] = useState(true);
  const [generation,setGeneration] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout>|undefined;
    async function load() {
      if (document.hidden) { timer = setTimeout(() => void load(),6000); return; }
      setLoading(true);
      try {
        const next = check(await request<T>(`${WORK}/items/${itemId}/${route}`,'GET',undefined,controller.signal));
        if (controller.signal.aborted) return;
        setValue(next); setError('');
        if (continues(next)) timer = setTimeout(() => void load(),6000);
      } catch (reason) {
        if (controller.signal.aborted) return;
        setError(reason instanceof Error ? reason.message : '처리 상태를 확인하지 못했어요.');
      } finally { if (!controller.signal.aborted) setLoading(false); }
    }
    void load();
    return () => { controller.abort(); clearTimeout(timer); };
  },[itemId,revision,route,check,continues,generation]);
  return {value,error,loading,refresh:() => setGeneration(previous => previous+1)};
}
