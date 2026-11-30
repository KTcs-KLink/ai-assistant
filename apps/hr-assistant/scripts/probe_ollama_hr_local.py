"""Three neutral prompts verify the local model, tokenizer and prompt transitions."""
import json
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from server.ollama_local import enforce_local_only,OllamaClient,OUTPUT,write_json


def main():
    enforce_local_only()
    client=OllamaClient(receipts=OUTPUT/'runtime/cache-off-probe-receipts')
    results=[]
    for label in ['첫 번째 준비 확인','다른 문장으로 전환하는 두 번째 확인','서로 다른 마지막 요청 확인']:
        value,receipt=client.complete('입력은 연결 점검용이다. ready에 true만 반환하라.',
            dict(request=label),dict(type='object',properties=dict(ready=dict(type='boolean')),
                required=['ready'],additionalProperties=False),phase='cache_off_transition_probe',max_tokens=40)
        results.append(dict(value=value,receipt=receipt))
        write_json(OUTPUT/'runtime/cache-off-probe.json',dict(state='COMPLETED' if len(results)==3 else 'IN_PROGRESS',
            requests=len(results),results=results,openai_api_calls=0,project_data_in_prompts=False))
        print(json.dumps(dict(completed=len(results),ready=value.get('ready'),tokens=receipt['prompt_eval_count'])),flush=True)


if __name__=='__main__':main()
