#!/usr/bin/env node
/**
 * 网关体检：判断一个 OpenAI 兼容端点能不能真的跑 agent。
 *
 * 核心判据是**工具结果回填**——在假工具的返回值里埋一个特征串，
 * 只有模型的回答里出现那个串，才算结果真的送达。
 * 只看 HTTP 200、只看"有没有回复"、只看"有没有发起 tool_calls"，
 * 三种都会被有缺陷的网关骗过去（junli 网关就是三项全过、结果全丢）。
 *
 * 用法: node --use-env-proxy gw_check.mjs <baseUrl> <key> <model> [更多model...]
 */
const [BASE, KEY, ...MODELS] = process.argv.slice(2);
if (!BASE || !KEY || !MODELS.length) {
  console.error('用法: node gw_check.mjs <baseUrl> <key> <model...>'); process.exit(1);
}
const SENTINEL = 'ZQ-7391';
const TOOLS = [{ type:'function', function:{ name:'get_weather', description:'Get weather for a city',
  parameters:{ type:'object', properties:{ city:{type:'string'} }, required:['city'] } } }];

const post = async (body) => {
  const r = await fetch(`${BASE}/chat/completions`, { method:'POST',
    headers:{ Authorization:`Bearer ${KEY}`, 'Content-Type':'application/json' },
    body: JSON.stringify(body) });
  const t = await r.text();
  try { return { status:r.status, json: JSON.parse(t) }; }
  catch { return { status:r.status, json:null, raw:t.slice(0,120) }; }
};

for (const model of MODELS) {
  const row = { model, 聊天:'—', 发起工具:'—', 工具结果:'—', 并行:'—' };

  // 1 聊天
  const a = await post({ model, max_tokens:32, messages:[{role:'user',content:'reply exactly: PONG'}] });
  const t1 = a.json?.choices?.[0]?.message?.content ?? '';
  row.聊天 = /PONG/i.test(t1) ? 'OK' : `失败(${a.status}${a.raw?' '+a.raw:''})`;

  // 2 发起工具调用
  const msgs = [{ role:'user', content:'Weather in Beijing? Use the tool, then report the code field verbatim.' }];
  const b = await post({ model, max_tokens:400, tools:TOOLS, messages:msgs });
  const am = b.json?.choices?.[0]?.message;
  const tc = am?.tool_calls?.[0];
  row.发起工具 = tc ? 'OK' : `失败(${b.status})`;

  // 3 工具结果回填 —— 决定能不能跑 agent
  if (tc) {
    msgs.push(am, { role:'tool', tool_call_id: tc.id,
      content: JSON.stringify({ temp:'25C', sky:'sunny', code:SENTINEL }) });
    const c = await post({ model, max_tokens:400, tools:TOOLS, messages:msgs });
    const t3 = c.json?.choices?.[0]?.message?.content ?? JSON.stringify(c.json||c.raw).slice(0,100);
    row.工具结果 = new RegExp(SENTINEL).test(String(t3)) ? '✅ 送达' : `❌ 丢 (${String(t3).slice(0,50).replace(/\n/g,' ')})`;

    // 4 并行两个调用（junli 在这里硬报 400）
    const T2 = [...TOOLS, { type:'function', function:{ name:'get_time', description:'Get time',
      parameters:{ type:'object', properties:{ city:{type:'string'} }, required:['city'] } } }];
    const m2 = [{ role:'user', content:'Weather AND time in Beijing? call both tools.' }];
    const d = await post({ model, max_tokens:400, tools:T2, messages:m2 });
    const calls = d.json?.choices?.[0]?.message?.tool_calls || [];
    if (calls.length >= 2) {
      m2.push(d.json.choices[0].message,
        { role:'tool', tool_call_id:calls[0].id, content:`code ${SENTINEL}` },
        { role:'tool', tool_call_id:calls[1].id, content:'14:30' });
      const e = await post({ model, max_tokens:400, tools:T2, messages:m2 });
      const t4 = e.json?.choices?.[0]?.message?.content ?? '';
      row.并行 = e.status !== 200 ? `❌ HTTP ${e.status}`
        : (new RegExp(SENTINEL).test(String(t4)) ? '✅ 送达' : '❌ 丢');
    } else row.并行 = `模型只发了 ${calls.length} 个`;
  }
  console.log(`${row.model.padEnd(24)} 聊天 ${row.聊天.padEnd(6)} 发起工具 ${row.发起工具.padEnd(6)} 工具结果 ${row.工具结果.padEnd(30)} 并行 ${row.并行}`);
}
