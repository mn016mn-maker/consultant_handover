// Node 기본 모듈만 사용하는 tester SSE 렌더링 회귀 검사.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const html = fs.readFileSync(path.join(__dirname, '../static/intent_tester.html'), 'utf8');
const fields = new Map();
function field(id) {
  if (!fields.has(id)) fields.set(id, {
    value: '', checked: true, disabled: false, innerHTML: '', textContent: '',
    addEventListener() {}, querySelectorAll() { return []; },
  });
  return fields.get(id);
}
const sandbox = {
  document: { querySelector: field, querySelectorAll: () => [] },
  requestAnimationFrame: callback => callback(),
  TextDecoder, TextEncoder, Uint8Array, console,
  crypto: {randomUUID: () => 'test-request-id'},
};
const bootstrap = {agent_codes:['RP'], subagent_codes:['RP']};
const code = html.match(/<script>([\s\S]*?)<\/script>/)[1]
  .replace('__SC_AX_TESTER_BOOTSTRAP__', JSON.stringify(bootstrap));
vm.runInNewContext(code + `
  globalThis.ui = {initializeStreamState, handleStreamEvent, renderLogs, renderAnswer, requestStream, escapeHtml, state:()=>streamState};
`, sandbox);
const ui = sandbox.ui;
ui.initializeStreamState({message:'테스트', agent_code:null});
ui.handleStreamEvent({event:'thread_id',data:'thread-kept'});
ui.handleStreamEvent({event:'intent',data:{intent:'RP'}});
ui.handleStreamEvent({event:'token',data:'답변'});
ui.handleStreamEvent({event:'token_usage',data:{input_tokens:100,output_tokens:20}});
ui.handleStreamEvent({event:'trace',data:{phase:'FAILED',stage:'복구 가능한 실패'}});
ui.handleStreamEvent({event:'end',data:'[DONE]'});
assert.equal(ui.state().threadId, 'thread-kept');
assert.equal(ui.state().intent, 'RP');
assert.equal(ui.state().answer, '답변');
assert.equal(ui.state().tokenUsage.input_tokens, 100);
assert.equal(ui.state().status, 'COMPLETED'); // 진단 실패와 최종 응답 실패를 구분.

ui.initializeStreamState({message:'주소 조회'});
ui.handleStreamEvent({event:'thread_id',data:'pending-thread'});
ui.handleStreamEvent({event:'action',data:[{code:'NEXT_PAGE',type:'choice',allowedValues:['yes','no']}]});
ui.handleStreamEvent({event:'end',data:'[DONE]'});
assert.equal(ui.state().status,'INPUT_REQUIRED');
assert.equal(ui.state().threadId,'pending-thread');
assert.equal(field('#message').disabled,true);

ui.handleStreamEvent({event:'log',data:{time:'2026-11-26T12:00:00.000+09:00',level:'INFO',logger:'my.logger',message:'직접 작성한 로그'}});
assert.equal(ui.state().logs.length,1);
assert.match(ui.renderLogs(ui.state().logs),/직접 작성한 로그/);
assert.match(ui.renderLogs([{level:'ERROR',message:'<script>bad</script>'}]), /&lt;script&gt;/);
assert.doesNotMatch(ui.renderLogs([{level:'INFO',message:'<script>bad</script>'}]), /<script>/);
assert.equal(ui.escapeHtml('<script>'), '&lt;script&gt;');
const formattedLog = '2026-11-26 INFO 내로그 | 단계=조회 | 위치=app.py:123\n  - 상세 내용';
const renderedLog = ui.renderLogs([{level:'INFO',message:formattedLog,source:'중복하면 안됨'}]);
assert.ok(renderedLog.includes(formattedLog));
assert.ok(!renderedLog.includes('중복하면 안됨'));
assert.ok(!renderedLog.includes('<dt>'));
assert.match(ui.renderAnswer('|항목|값|\n|---|---|\n|점수|2|'), /<table/);
assert.match(ui.renderAnswer('|항목|값|\n|---|---|\n|<script>|2|'), /&lt;script&gt;/);
assert.doesNotMatch(ui.renderAnswer('<script>'), /<script>/);

async function checkWire() {
  field('#access-token').value = 'test-only-token';
  field('#session-id').value = 'test-session';
  let captured;
  sandbox.fetch = async (url, options) => {
    captured = {url, options};
    let sent = false;
    return {ok:true, status:200, headers:{get:()=>null}, body:{getReader:()=>({
      read:async()=> sent ? {done:true} : (sent=true, {done:false,value:new TextEncoder().encode(
        'data: {"event":"token","data":"답변"}\r\n\r\ndata: {"event":"end","data":"[DONE]"}\r\n\r\n'
      )}),
    })}};
  };
  const events=[];
  await ui.requestStream('tester/chat', {message:'질문', session_id:'legacy', access_token:'legacy'}, x=>events.push(x));
  assert.equal(captured.options.headers['X-Genos-Session-Id'],'test-session');
  assert.equal(captured.options.headers['X-Debug-Trace'],'true');
  assert.equal(JSON.parse(captured.options.body).session_id,undefined);
  assert.equal(JSON.parse(captured.options.body).access_token,undefined);
  assert.equal(events.at(-1).data,'[DONE]');
  assert.equal(events.filter(x=>x.event==='token').length,1);
  const failureEvents=[];
  sandbox.fetch = async()=>({ok:false,status:500,headers:{get:()=>null},text:async()=>JSON.stringify({
    error:{message:'조회 실패'},tester_logs:[{level:'INFO',message:'앞단계 완료'},{level:'ERROR',message:'조회 실패'}],
  })});
  await assert.rejects(ui.requestStream('tester/chat', {message:'질문'}, x=>failureEvents.push(x)), /HTTP 500/);
  assert.equal(failureEvents.filter(x=>x.event==='log').length,2);
  assert.equal(failureEvents.find(x=>x.event==='log').data.message,'앞단계 완료');
  console.log('Tester UI contract checks passed.');
}
checkWire().catch(error=>{console.error(error);process.exitCode=1;});
