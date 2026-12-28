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
  vm.runInContext(`deviceStatus = {sources:{train:{state:'LIVE',updated:1700000000}},
    rail:{source:'huxley2',fallback:true,error:'HTTP 500',retry_after:120}};renderHealth()`, context);
  assert.match(elements['source-health'].innerHTML, /Huxley2（备用）.*主源.*HTTP 500.*2 分钟/);
  vm.runInContext(`deviceStatus = {sources:{train:{state:'ERROR',updated:1700000000}},
    rail:{source:'trainiac',fallback:false,error:'TIMEOUT',retry_after:25}};renderHealth()`, context);
  assert.match(elements['sources-health'].innerHTML, /上次成功.*Trainiac.*请求超时.*25 秒/);
  vm.runInContext(`deviceStatus = {sources:{train:{state:'ERROR',updated:1700000000}},
    rail:{source:'huxley2',fallback:true,error:'TIMEOUT',fallback_error:'HTTP 503',retry_after:30}};renderHealth()`, context);
  assert.match(elements['sources-health'].innerHTML, /上次来源 Huxley2（备用）.*主源请求超时.*备用源.*HTTP 503/);
  vm.runInContext(`sources.calendar = {schema:{ical_url:{type:'string',secret:true}},
    secret_fields:{ical_url:true},config:{}}`, context);
  const html = vm.runInContext(`renderField('calendar','ical_url',sources.calendar.schema.ical_url,
    {ical_url:'fixture-only'},'page')`, context);
  assert.ok(!html.includes('fixture-only'));
  assert.match(html, /留空保留/);
  const id = 'field_page_calendar_ical_url';
  elements[id] = {value:''};
  elements[id+'_clear'] = {checked:false};
  const form = () => vm.runInContext(`collectSourceConfig('calendar','page')`,context);
  assert.deepEqual(Object.keys(form()), []);
  elements[id].value = 'replacement';
  assert.equal(form().ical_url, 'replacement');
  elements[id+'_clear'].checked = true;
  assert.equal(form().ical_url, '');
  vm.runInContext(`applyStateToUI = () => {};
    state = {apps:{uk_station:{},system_status:{}}};
    for (const app_id of ['__proto__','constructor',['__proto__'],'uk_station','system_status']) {
      handleWSMessage({type:'app_layout_changed',app_id,layout:'single',slots:['mock']});
      handleWSMessage({type:'app_settings_changed',app_id,app_settings:{language:'en'}});
    }`,context);
  assert.equal(vm.runInContext(`['layout','slots','app_settings'].some(key =>
    key in Object.prototype || Object.hasOwn(Object,key))`,context),false);
  assert.equal(vm.runInContext(`Object.values(state.apps).every(app =>
    app.layout==='single' && app.slots[0]==='mock' && app.app_settings.language==='en')`,context),true);
  console.log('PASS console settings, health, rail failover and write-only credentials');
})().catch(error=>{console.error(error);process.exitCode=1;});
