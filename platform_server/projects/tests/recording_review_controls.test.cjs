const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const html = fs.readFileSync(path.join(__dirname,'../templates/projects/recording_review.html'),'utf8');
const script = html.match(/<script>([\s\S]*?)<\/script>/)[1];

test('alternative playback uses its own span; selection resets approvals without saving', async () => {
  const fields = {start:{value:''},end:{value:''},words:{value:'yes'},join:{value:'good'}};
  const row = {querySelector: selector => fields[Object.keys(fields).find(k => selector.includes(k+'_'))]};
  const button = dataset => ({dataset, closest:()=>row, addEventListener:(_,fn)=>{dataset.click=fn;}});
  const proposal = button({context:'1.5',proposalStart:'0',proposalEnd:'0.8'});
  const main = button({context:'0'});
  const use = button({proposalStart:'0',proposalEnd:'0.8'});
  const events = {}; let plays=0,pauses=0;
  const audio = {currentTime:0, addEventListener:(name,fn)=>{events[name]=fn;},
    play:()=>{plays++;return Promise.resolve();},pause:()=>{pauses++;}};
  vm.runInNewContext(script,{document:{getElementById:()=>audio,
    querySelectorAll:s=>s==='[data-context]'?[proposal,main]:s==='[data-use-proposal]'?[use]:[]}});
  proposal.dataset.click(); await Promise.resolve();
  assert.equal(plays,1);assert.equal(audio.currentTime,0);
  audio.currentTime=2.31;events.timeupdate();assert.equal(pauses,1);
  assert.equal(fields.start.value,'');
  use.dataset.click();
  assert.equal(fields.start.value,'0');assert.equal(fields.end.value,'0.8');
  assert.equal(fields.words.value,'');assert.equal(fields.join.value,'');
  main.dataset.click();await Promise.resolve();assert.equal(plays,2);
  audio.currentTime=0.81;events.timeupdate();assert.equal(pauses,2);
});
