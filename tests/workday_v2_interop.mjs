// Offline adapter for the real Workday TypeScript handler. Each fetch goes to a Python TestClient.
import assert from "node:assert/strict";
import {createInterface} from "node:readline";
import {pathToFileURL} from "node:url";
const {handleApprovalHubRequest} = await import(pathToFileURL(process.argv[2]));
const lines = createInterface({input:process.stdin})[Symbol.asyncIterator]();
async function read() { return JSON.parse((await lines.next()).value); }
const {env, subject} = await read();
async function fetcher(url, init) {
  const {origin, pathname, search} = new URL(url);
  assert.equal(origin, "https://synthetic.invalid");
  console.log(JSON.stringify({path:pathname+search, method:init.method, body:init.body,
    headers:Object.fromEntries(new Headers(init.headers))}));
  const {status, body} = await read();
  return Response.json(body, {status});
}
const origin = "https://test.invalid";
let csrf = "";
async function call(query="", data) {
  const request = new Request(origin+"/api/approval-hub/v2"+query, {
    method:data ? "POST" : "GET",
    headers:{"oai-authenticated-user-id":subject,"oai-authenticated-user-email":env.WORKDAY_OWNER_EMAIL,
      "Content-Type":"application/json",Origin:origin,"Sec-Fetch-Site":"same-origin","X-Workday-CSRF":csrf},
    body:JSON.stringify(data)
  });
  const response = await handleApprovalHubRequest(request,env,{fetcher});
  const result = await response.json();
  assert.equal(response.status,200, result.error?.code);
  if (result.csrf_token) csrf = result.csrf_token;
  return result;
}
assert.equal((await call("?operation=integrations")).integrations[0].id,"gamcp");
const list = await call();
assert.equal(list.requests.length,2);
for (const [i,row] of list.requests.entries()) {
  const common = {id:row.id,expected_revision:row.revision,manifest_sha256:row.manifest_sha256,
      selected_item_ids:row.items.map(item=>item.id)};
  const approved = await call("",{...common,operation:"decision",decision:"approved",
    idempotency_key:crypto.randomUUID(),execution_intent:i ? "approve_only" : "execute_now"});
  if (i) {
    assert.equal(approved.request.execution_authorization,null);
    const authorized = await call("", {...common,operation:"execute", idempotency_key:crypto.randomUUID()});
    assert.equal(authorized.request.execution_authorization.by,subject);
  } else assert.equal(approved.request.execution_authorization.by,subject);
  const detail = await call("?operation=detail&id="+row.id);
  assert.equal(detail.request.execution_status,"succeeded");
}
console.log(JSON.stringify({success:true}));
process.exit(0);
