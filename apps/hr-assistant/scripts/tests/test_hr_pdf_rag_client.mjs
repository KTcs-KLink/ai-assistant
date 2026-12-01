import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {stripTypeScriptTypes} from 'node:module';
const code=stripTypeScriptTypes(readFileSync(new URL('../../web/src/hr/api.ts',import.meta.url),'utf8'),{mode:'transform'});
const api=await import('data:text/javascript;base64,'+Buffer.from(code).toString('base64'));
const id='b'.repeat(32),sha='a'.repeat(64);
const source={id:'UP-'+id+'-0001',company:'USER_UPLOAD',access_scope:'SELF',uploaded_document_id:id,
  source_file_sha256:sha,version:'uploaded:'+sha,source_role:'uploaded_reference',page_start:2,page_end:3,
  original_url:'/api/benefits/hr/documents/'+id+'/original#page=2',human_approved:false,
  ktcs_applicable:false,answer_eligible:true,review_only:false,source_mapping_verified:true};
test('uploaded source requires its exact document, version and page URL',()=>{
  assert.equal(api.isUploadedSource(source),true);
  for(const patch of [{uploaded_document_id:'c'.repeat(32)},{version:'wrong'},
    {original_url:'https://example.com/file.pdf'},{original_url:'/api/benefits/hr/documents/'+id+'/original#page=3'}])
    assert.equal(api.isUploadedSource({...source,...patch}),false);
});
test('uploaded source cannot claim company approval or a shared data scope',()=>{
  for(const patch of [{company:'KEPCO'},{access_scope:'ALL'},{human_approved:true},
    {ktcs_applicable:true},{answer_eligible:false},{review_only:true},{source_mapping_verified:false}])
    assert.equal(api.isUploadedSource({...source,...patch}),false);
});
test('uploaded source page boundaries must stay inside the accepted PDF',()=>{
  for(const patch of [{page_start:0},{page_end:1},{page_start:1.5},{page_end:21}])
    assert.equal(api.isUploadedSource({...source,...patch}),false);
});
