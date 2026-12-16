// Exercise the production console handlers in isolation. No server or device writes.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const source = fs.readFileSync(path.join(__dirname, '../piboard/web/static/app.js'), 'utf8');
const elements = {
  language: {value:'en'}, overview_rail:{value:'hide'}, orientation:{value:'portrait'},
  'source-health':{}, 'sources-health':{}, 'status-health':{}, 'display-summary':{},
};
const writes = [];
const context = vm.createContext({
  DEFAULT_APP_ID:'uk_station',
  document:{addEventListener(){}, getElementById:id=>elements[id]},
  fetch:async (url, options) => {
    writes.push([url, JSON.parse(options.body)]);
    return {ok:true,text:async()=>'{}'};
  },
});
vm.runInContext(source.replace(/bootstrap\(\);\s*$/, ''), context);
(async () => {
  await vm.runInContext('pushSettings()', context);
  assert.equal(writes[0][0], '/api/app/uk_station/settings');
  assert.equal(writes[0][1].language, 'en');
  assert.equal(writes[0][1].overview_rail, false);
  assert.match(elements['display-summary'].innerHTML, /经典英文/);
  vm.runInContext("deviceStatus = {sources:{weather:{state:'LIVE'},calendar:{state:'MOCK'},train:{state:'ERROR'}}}; renderStatus()", context);
  for (const id of ['source-health','sources-health','status-health']) {
    const html = elements[id].innerHTML;
    assert.match(html, /列车 · 更新失败/);
    assert.match(html, /日程 · 演示/);
    assert.match(html, /天气 · 已更新/);
  }
  console.log('PASS console settings, summary and three source-health views');
})().catch(error=>{console.error(error);process.exitCode=1;});
