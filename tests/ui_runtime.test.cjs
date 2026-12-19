const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const html = fs.readFileSync(path.join(__dirname, '../src/realty_signal/web/index.html'), 'utf8');
const signalV2 = fs.readFileSync(path.join(__dirname, '../src/realty_signal/web/signal-v2.js'), 'utf8');
const extract = (start, end) => html.slice(html.indexOf(start), html.indexOf(end));

function reportFunctions() {
  const ctx=vm.createContext({});
  vm.runInContext(extract('function formatManwon(', 'const _eok =') +
    signalV2.slice(signalV2.indexOf('const esc ='),signalV2.indexOf('const enabled =')) +
    signalV2.slice(signalV2.indexOf('function listingPriceSummary('),signalV2.indexOf('function listingComplexContext(')) +
    signalV2.slice(signalV2.indexOf('function listingBudgetSummary('),signalV2.indexOf('function showReportDrawer(')),ctx);
  return ctx;
}

test('asking prices, cash, and comparable medians retain their original precision', () => {
  const ctx=reportFunctions();
  for (const [value,display] of [[50000,'5억원'],[50001,'5억 1만원'],[50999.5,'5억 999.5만원'],
    ['49870','4억 9,870만원'],[45,'45만원'],[0,'0원'],[null,'–'],['','–'],[true,'–'],[NaN,'–'],[-100,'–']]) {
    assert.equal(ctx.formatManwon(value),display);
  }
});

test('model reference is explicit, separate from the raw median, and hidden on stale quotes', () => {
  const ctx=reportFunctions();
  const price={상태:'보류',입력층:4,중앙값:null,호가차이율:null,adjusted:{price:50000,count:8,area_m2:59.97,
    raw_median:48000,floor_median:46500,gap_pct:-10,first:'2026-08',last:'2026-10',index_date:'2026-12-14'}};
  assert.match(ctx.listingPriceSummary(price,[],false),/실거래 기반 추정가보다 10% 낮아요/);
  assert.match(ctx.listingPriceChart({asking_manwon:45000},price),/실거래 기반 추정가/);
  assert.doesNotMatch(ctx.listingPriceChart({asking_manwon:45000},price),/실거래 중앙값/);
  assert.match(ctx.adjustmentDetails(price,{region:'테스트구'}),/4층 기준[\s\S]*테스트구 가격 변동[\s\S]*2026-12-14/);
  assert.equal(ctx.adjustmentDetails(price,{stale:true}),'');
  assert.equal(ctx.listingPriceChart({asking_manwon:45000,source_conflict:true},price),'');
  assert.equal(ctx.listingAdjusted({...price,adjusted:{...price.adjusted,count:2}}),null);
  assert.match(ctx.listingPriceSummary(price,[],true),/현재 호가를 먼저 확인/);
});

test('report price bars share a zero baseline and do not invent a recommendation', () => {
  const ctx=reportFunctions();
  const price={상태:'관측비교',표본수:3,중앙값:50000,호가차이율:-10};
  const result=ctx.listingPriceChart({asking_manwon:45000},price);
  const history={...price,비교개월:12,match_method:'parcel_apt_seq'};
  assert.match(ctx.listingPriceSummary(history,[],false),/12개월 거래 중앙값보다 10% 낮아요/);
  assert.match(ctx.priceBandFacts({},history),/급매 판정과 가격 차이 순위에서 제외/);
  assert.match(ctx.listingTradeFacts(history),/국토부 단지번호 대조/);
  assert.match(ctx.listingTradeFacts({...history,match_method:'building_apt_seq'}),/건물 동·국토부 단지번호 대조/);
  const reference={상태:'보류',전체층참고:{건수:3,최저:45000,최고:50000,층범위:[12,18]}};
  assert.equal(ctx.listingPriceHeading(price),'호가, 최근 거래와 비교하면?');
  assert.equal(ctx.listingPriceHeading(history),'호가와 과거 거래 비교');
  assert.equal(ctx.listingPriceHeading({...reference,비교개월:12}),'최근 6개월 전체 층 거래 범위');
  assert.equal(ctx.listingPriceHeading({상태:'보류',비교개월:12}),'실거래 비교 근거');
  assert.equal(ctx.listingPriceHeading({...reference,전체층참고:{건수:1}}),'실거래 비교 근거');
  assert.match(ctx.listingPriceSummary(reference,[],false),/전체 층.*4억 5,000만원.*5억원/);
  assert.equal(ctx.listingPriceChart({asking_manwon:40000},reference),'');
  assert.match(result,/width:90%/);
  assert.match(result,/width:100%/);
  assert.match(result,/이 매물 호가[\s\S]*4억 5,000만원[\s\S]*실거래 중앙값[\s\S]*5억원/);
  assert.match(result,/적정 매수가를 뜻하지 않습니다/);
  for (const item of [{asking_manwon:45000,stale:true},{asking_manwon:45000,source_conflict:true},
    {asking_manwon:null},{asking_manwon:NaN},{asking_manwon:-1}]) {
    assert.equal(ctx.listingPriceChart(item,price),'');
  }
  for (const sample of [null,0,2,NaN,'not-a-number']) {
    const insufficient={...price,표본수:sample};
    assert.equal(ctx.listingPriceChart({asking_manwon:45000},insufficient),'');
    assert.doesNotMatch(ctx.listingPriceSummary(insufficient,[],false),/10% 낮아요/);
    assert.doesNotMatch(ctx.listingTradeFacts(insufficient),/v2-fact-grid/);
  }
});

test('report price states retain uncertainty and escape source-provided text', () => {
  const ctx=reportFunctions();
  assert.match(ctx.listingPriceSummary({},['trade_cache_unavailable'],false),/id="v2RefreshTrades"/);
  assert.doesNotMatch(ctx.listingPriceSummary({},['trade_cache_unavailable'],true),/id="v2RefreshTrades"/);
  assert.match(ctx.listingPriceSummary({},[],true),/현재 호가를 먼저 확인/);
  const result=ctx.listingTradeFacts({상태:'보류',이유:'<img src=x onerror=alert(1)>'});
  assert.doesNotMatch(result,/<img/);
  assert.match(result,/&lt;img/);
});

test('report budget distinguishes no headroom, excess and profile outage', () => {
  const ctx=reportFunctions();
  assert.match(ctx.listingBudgetSummary({status:'within',gap_manwon:0},[]),/<strong>0원<\/strong> 남습니다/);
  assert.match(ctx.listingBudgetSummary({status:'above',gap_manwon:-2000},[]),/2,000만원/);
  assert.match(ctx.listingBudgetSummary({status:'within',gap_manwon:null},[]),/내 자금을 입력/);
  assert.match(ctx.listingBudgetSummary({status:'within',gap_manwon:1000},['buyer_profile_unavailable']),/불러오지 못했어요/);
  const conflict=ctx.listingBudgetSummary({status:'unknown',reason_code:'source_conflict',reason:'원천 충돌'},[]);
  assert.match(conflict,/예산 비교를 보류합니다.*원천 충돌/);
  assert.doesNotMatch(conflict,/id="v2BudgetSetup"/);
});

test('report highlights do not repeat price evidence and escape remaining observations', () => {
  const ctx=reportFunctions();
  const result=ctx.listingHighlights({positive:[{text:'repeated',evidence:'trades'}],
    cautions:[{text:'<script>unsafe</script>',evidence:'listing'}]});
  assert.doesNotMatch(result,/repeated|<script>/);
  assert.match(result,/&lt;script&gt;/);
});

test('region and complex price tiers share one five-step wording with explicit scope', () => {
  const ctx=vm.createContext({});
  vm.runInContext(extract('const _GRADE_NAMES=', '// ===== 매물 공통 카드 요소'),ctx);
  for(const [code,rank,name] of [['A',1,'상'],['B',2,'중상'],['C',3,'중'],['D',4,'중하'],['E',5,'하']]){
    assert.match(ctx.regionGradeBadge(code),new RegExp(`지역 가격대 ${name}(?![가-힣])`));
    assert.match(ctx.gradeBadge(rank),new RegExp(`단지 가격대 ${name}(?![가-힣])`));
  }
  assert.equal(ctx.regionGradeBadge('X'),'–');
  assert.equal(ctx.gradeBadge(6),'–');
  assert.doesNotMatch(html,/id="imjangDlg"|openImjang\(/);
});

test('stale KB cycle keeps the last calculation separate from the current phase', () => {
  const ctx=vm.createContext({esc:x=>String(x)});
  vm.runInContext(extract('function _cycleUnavailableHtml(', 'function cycleInsight(phase){'),ctx);
  const held=ctx._cycleUnavailableHtml({status:'held',observed_phase:'상승기',asof:'2026-10-01',
    reason:'KB 자료 확인 필요'});
  assert.match(held,/현재 국면 판단 보류/);
  assert.match(held,/마지막 계산 국면 · 상승기.*과거 참고/);
  assert.doesNotMatch(held,/현재 국면 \(2026-10-01/);
  assert.match(html,/id="cycleBtn"[^>]*>과거 국면 재구성<\/button>/);
  assert.match(html,/당시 발행 판정이나 향후 순서 예측이 아닙니다/);
});

test('Nick chat entry points and free-form question composer are absent while reports remain', () => {
  assert.doesNotMatch(html, /askNick|nickCxBtn|advFab|advChatTab|advInput|advSend|닉에게|Nick에게|닉과 대화|\/api\/advisor\/stream/);
  assert.doesNotMatch(signalV2, /Nick 호출|v2ExplainQuestion|이 리포트에 질문하기/);
  assert.match(html, /id="advReport"/); // read-only rollout fallback
  assert.match(signalV2, /근거를 더 쉽게 읽기/);
  assert.doesNotMatch(signalV2, /data-v2-quick-question/);
  assert.match(html, /id="listingCompareDlg"/);
});

test('retrospective scorecards are not sold as published prediction performance', () => {
  assert.match(html, /과거 자료로 재구성한 연구용 비교/);
  assert.match(html, /실제 발행 성과나 미래 상승 확률/);
  assert.match(html, /시그널의 인과적 기여나 향후 수익을 증명하지 않습니다/);
  assert.match(html, /과거 등급 변경 로그의 12주 방향 비교/);
  assert.doesNotMatch(html, /검증된 시그널|정말 맞나요\?|초과가 시그널의 실제 기여분/);
});

test('same-week sell-risk explanation enrichment is not described as a source revision', () => {
  assert.match(signalV2, /changed === 'explanation_change'/);
  assert.match(signalV2, /판정은 유지되며 매도주의 보정 근거 설명이 추가됐습니다/);
});

test('market charts do not label the ungraded buyer-demand ladder as an actionable signal', () => {
  assert.match(html, /buyer_demand_buy, name:'매수세 참고선'/);
  assert.doesNotMatch(html, /buyer_demand_buy, name:'매수신호'/);
});

test('listing cards name source and grade inconsistencies instead of a generic outage', () => {
  const ctx=vm.createContext({});
  vm.runInContext(extract('const _LA_HOLD_REASONS=', 'function _laRenderHoldSummary('),ctx);
  assert.equal(ctx._laHoldLabel('market_inputs_mismatch'),'수급 수치와 KB 원본 불일치');
  assert.equal(ctx._laHoldLabel('grade_rule_mismatch'),'매수 등급과 판정 조건 불일치');
});

test('KB national affordability is not presented as the opposite HF burden index or a district metric', () => {
  assert.match(html, /전국 아파트 주택구매력지수/);
  assert.match(html, /전국 구매력지수/);
  assert.match(html, /높을수록 구매력 증가/);
  assert.match(html, /이 지역이나 개인의 구매력은 아닙니다/);
  assert.doesNotMatch(html, /한국주택금융공사 K-HAI|높을수록 비쌈/);
  assert.match(html, /\['주택담보대출금리','KB부동산 데이터허브/);
});

test('regional trend chart does not overlay one national affordability line on every district', () => {
  const chart = extract('function drawChart(', '// 거시 추세 미니차트');
  assert.doesNotMatch(chart, /mc\.구매력|주택구매력지수/);
  assert.match(html, /전국 구매력지수는 이 지역의 지표가 아니므로 차트에 겹치지 않으며/);
});

test('KB freshness legend changes to held at the same nine-calendar-day boundary as signal assessment', async () => {
  const box={innerHTML:''}, source={textContent:''};
  const now=Date.parse('2026-10-04T00:00:00Z')/1000;
  const data={now,기준일:'2026-09-25',sources:[{key:'signal',label:'KB 시장 시그널',asof:'2026-09-25',ts:now,cycle:'주간'}]};
  const ctx=vm.createContext({
    document:{getElementById:id=>id==='freshBox'?box:id==='sourceAsOf'?source:null},
    fetch:async()=>({json:async()=>data}),
  });
  vm.runInContext(extract('async function readDuringDeploy(', 'async function checkClientVersion('),ctx);
  vm.runInContext(extract('function _relTime(', 'async function openHistModal('),ctx);
  await ctx.loadFreshness();
  assert.match(box.innerHTML,/시그널 판단 보류/);
  assert.match(box.innerHTML,/background:#dc2626/);
  assert.doesNotMatch(box.innerHTML,/KB 관측 14일 이내/);
  data.sources[0].asof='2026-09-26';
  await ctx.loadFreshness();
  assert.doesNotMatch(box.innerHTML,/시그널 판단 보류/);
  assert.match(box.innerHTML,/background:#204fa6/);
});

test('KB freshness uses the Korean date at midnight rather than elapsed UTC hours', async () => {
  const box={innerHTML:''};
  const data={now:Date.parse('2026-10-08T14:59:59Z')/1000,기준일:'2026-09-30',
    sources:[{key:'signal',label:'KB 시장 시그널',asof:'2026-09-30',ts:0,cycle:'주간'}]};
  const ctx=vm.createContext({
    document:{getElementById:id=>id==='freshBox'?box:null},
    fetch:async()=>({json:async()=>data}),
  });
  vm.runInContext(extract('async function readDuringDeploy(', 'async function checkClientVersion('),ctx);
  vm.runInContext(extract('function _relTime(', 'async function openHistModal('),ctx);
  await ctx.loadFreshness();
  assert.doesNotMatch(box.innerHTML,/시그널 판단 보류/);
  assert.match(box.innerHTML,/관측 8일 전/);
  assert.match(box.innerHTML,/background:#204fa6/);
  data.now=Date.parse('2026-10-08T15:00:00Z')/1000;
  await ctx.loadFreshness();
  assert.match(box.innerHTML,/9일 전/);
  assert.match(box.innerHTML,/관측 9일 전 · 시그널 판단 보류/);
  assert.match(box.innerHTML,/시그널 판단 보류/);
  assert.match(box.innerHTML,/background:#dc2626/);
  data.sources[0].asof='2026-10-10';
  await ctx.loadFreshness();
  assert.match(box.innerHTML,/관측일 미확인 · 시그널 판단 보류/);
  assert.match(box.innerHTML,/background:#94a3b8/);
});

test('a failed zone request is distinct from a valid empty filtered search', async () => {
  const st={}, rows={}, data={status:'unavailable',zones:[],total:null};
  const ctx=vm.createContext({document:{getElementById:id=>id==='rdZoneStatus'?st:rows},
    URLSearchParams,fetch:async()=>({ok:true,json:async()=>data})});
  vm.runInContext(extract('let _rdZoneGeneration=', 'let _hbList='),ctx);
  await ctx.loadRedevZones();
  assert.match(st.textContent,/확인하지 못했습니다/);
  data.status='ready';data.total=0;
  await ctx.loadRedevZones();
  assert.equal(st.textContent,'검색 결과 0건');
});

test('private listing freshness separates scan failure, limited scope and quote age', async () => {
  const box={innerHTML:''};
  const now=Date.parse('2026-10-17T00:00:00Z')/1000;
  const data={now,기준일:'2026-10-12',sources:[
    {key:'hanbang',label:'일반 아파트 매매',ts:now-2*86400,last_attempt_at:now-3600,
      last_refresh_ok:false,failed_region_count:1,note:'관심단지만 수집',cycle:'하루 1회'},
    {key:'quicksale',label:'급매',ts:now-8*86400,last_attempt_at:now-86400,
      last_refresh_ok:true,note:'공급사 표시',cycle:'하루 1회'},
    {key:'certified',label:'찐매물',ts:now-86400,last_attempt_at:now-3600,
      last_refresh_ok:true,page_limited_region_count:1,note:'인증 매물',cycle:'하루 1회'},
    {key:'hanbang',label:'일반 매물',ts:now-300,last_attempt_at:now-300,
      last_refresh_ok:true,page_limited_region_count:1,page_size:90,max_pages:12,cycle:'하루 1회'},
    {key:'hanbang',label:'오래된 일반 매물',ts:now-9*86400,last_attempt_at:now-3600,
      last_refresh_ok:false,note:'이전 수집분',cycle:'하루 1회'},
  ]};
  const ctx=vm.createContext({document:{getElementById:id=>id==='freshBox'?box:null},
    fetch:async()=>({json:async()=>data})});
  vm.runInContext(extract('async function readDuringDeploy(', 'async function checkClientVersion('),ctx);
  vm.runInContext(extract('function _relTime(', 'async function openHistModal('),ctx);
  await ctx.loadFreshness();
  assert.match(box.innerHTML,/최근 갱신 실패 · 이전 수집분일 수 있음/);
  assert.match(box.innerHTML,/마지막 수집 7일 초과 · 호가 재확인/);
  assert.match(box.innerHTML,/하루 이상 경과 · 갱신 대기/);
  assert.match(box.innerHTML,/지역당 최대 1,080건 · 1곳 한도 도달/);
  assert.match(box.innerHTML,/마지막 수집 5분 전/);
  assert.match(box.innerHTML,/갱신 실패 · 마지막 수집 7일 초과/);
  assert.match(box.innerHTML,/마지막 갱신 시도/);
  assert.doesNotMatch(box.innerHTML,/현재 호가 확인|가격 우위 확인/);
  data.sources=[
    {key:'quicksale',label:'급매',ts:now-86400,last_refresh_ok:false,
      summary_only_count:3,failed_region_count:3,retry_at:now+1200},
    {key:'redev_candidates',label:'재건축 후보',ts:now-86400,max_age_seconds:30*86400,
      pending_count:7,failed_count:2,last_refresh_ok:false},
  ];
  await ctx.loadFreshness();
  assert.match(box.innerHTML,/개별 광고 미확인 · 이전 자료 유지/);
  assert.match(box.innerHTML,/3곳은 단지 요약만 제공/);
  assert.match(box.innerHTML,/20분 뒤부터 자동 재시도/);
  assert.match(box.innerHTML,/2곳 갱신 지연 · 최근 계산 어제/);
  assert.doesNotMatch(box.innerHTML,/갱신 실패/);
  data.sources[0].failed_region_count=4;
  data.sources[1].ts=now-31*86400;
  await ctx.loadFreshness();
  assert.match(box.innerHTML,/최근 갱신 실패 · 이전 수집분일 수 있음/);
  assert.match(box.innerHTML,/2곳 갱신 지연 · 30일 초과로 미표시/);
});

test('unverified regulation is not drawn or labeled as a current designation', () => {
  const map=vm.createContext({document:{querySelectorAll:()=>[]}});
  vm.runInContext(extract('let _REGULATION =', 'function initMap('),map);
  assert.equal(vm.runInContext("_regTags('노원구','11')",map),null);
  assert.equal(vm.runInContext("_choTip('reg','노원구',{},'11',null,null)",map),
    '노원구 · 현재 규제 지정 미검증');
  assert.match(html,/규제 지정 최신성 미확인 · 계약 전 공식 고시 확인/);
  const badge=vm.createContext({_eok:()=> '6억'});
  vm.runInContext(extract('function _bpRegBadge(', 'async function _loadComplexWatch('),badge);
  const rendered=badge._bpRegBadge({정책상태:'unverified',지역:'노원구',규제지역:true,
    자격설명:'무주택',절대한도:60000});
  assert.match(rendered,/규제·대출 규칙 최신성 미검증/);
  assert.match(rendered,/규제지역 가정/);
  assert.doesNotMatch(rendered,/>규제지역<|>비규제</);
});

test('comparison map reports unavailable boundaries without claiming unobserved price tiers', async () => {
  const ctx = vm.createContext({_uvGeo:null, fetch:async()=>({ok:false,json:async()=>({})})});
  vm.runInContext(extract("let _uvGeoError=''", 'function _geoRow('), ctx);
  assert.equal(await ctx._ensureGeo(), null);
  assert.match(vm.runInContext('_uvGeoError',ctx),/지역 경계 지도를 불러오지 못했습니다/);
  const valid = vm.createContext({_uvGeo:null,fetch:async()=>({ok:true,json:async()=>({type:'FeatureCollection',features:[]})})});
  vm.runInContext(extract("let _uvGeoError=''", 'function _geoRow('), valid);
  assert.deepEqual(JSON.parse(JSON.stringify(await valid._ensureGeo())),{type:'FeatureCollection',features:[]});
  assert.equal(vm.runInContext('_uvGeoError',valid),'');
  assert.match(html,/선택한 지역의 같은 면적 거래 중앙값만 표시합니다/);
  assert.doesNotMatch(html.split('id="view-undervalued"')[1].split('id="view-presale"')[0],/지도 색은 지역 평단가 가격대/);
});

test('optional Telegram opt-in stays in alerts, not ahead of home decisions', async () => {
  const el={innerHTML:''};
  let blocked=[{channel:'telegram',available:true,linked:false,
    reason:'연결 전입니다.',how:'알림에서 연결합니다.'}];
  const ctx=vm.createContext({document:{getElementById:id=>id==='dashNotify'?el:null},
    fetch:async()=>({ok:true,json:async()=>({blocked,note:'알림 상태를 확인해 주세요.'})}),
    esc:value=>String(value),switchTab(){},
    _dashCard:content=>`<div class="dash-card">${content}</div>`,_dashH:title=>`<h3>${title}</h3>`});
  vm.runInContext(extract('async function _loadNotifyStatus(){','async function _loadWeekly(){'),ctx);
  await ctx._loadNotifyStatus();
  assert.equal(el.innerHTML,'');
  assert.match(html,/id="tgBox"/);
  assert.match(html,/async function openTelegramConnect\(\)/);
  assert.match(html,/아침 브리핑과 관심단지·찜한 매물·청약 일정/);
  blocked=[{channel:'telegram',label:'텔레그램',available:true,linked:true,reason:'발송 오류'}];
  await ctx._loadNotifyStatus();
  assert.match(el.innerHTML,/알림 발송을 확인해 주세요/);
  assert.match(el.innerHTML,/발송 오류/);
});

test('home puts actions and weekly changes before long interest lists', () => {
  const home=extract('body.innerHTML=`<div id="dashComeback"', '  _loadPlan();');
  assert(home.indexOf('id="dashPlanWrap"')<home.indexOf('id="dashCxWrap"'));
  assert(home.indexOf('id="dashWeeklyWrap"')<home.indexOf('id="dashFavRegionWrap"'));
  assert(home.indexOf('id="dashNotify"')>home.indexOf('id="dashWeeklyWrap"'));
  assert.match(html,/height:calc\(100dvh - var\(--bottom-nav\) - var\(--hh,70px\)\)/);
});

test('home does not call a failed action feed an empty to-do list', async () => {
  const wrap={innerHTML:''};
  const ctx=vm.createContext({document:{getElementById:id=>id==='dashPlanWrap'?wrap:null},
    fetch:async()=>({ok:false,status:503}),_dashCard:content=>content,_dashH:title=>title});
  vm.runInContext(extract('async function _loadPlan(){','// ===== 이번 주 부동산 이슈'),ctx);
  await ctx._loadPlan();
  assert.match(wrap.innerHTML,/할 일을 불러오지 못했습니다/);
  assert.doesNotMatch(wrap.innerHTML,/새로 확인할 일이 없습니다/);
});

test('home weekly brief shows at most three verified region changes before the disclosure', async () => {
  const wrap={innerHTML:''};
  const row=(region)=>({region,current_verified:true,up:true});
  const data={ready:true,current_check_ready:true,stale_days:1,mine:[row('관심A'),row('관심B')],
    rest:[row('그외1'),row('그외2'),row('그외3'),row('그외4')],movers:[],totals:{}};
  const ctx=vm.createContext({document:{getElementById:id=>id==='dashWeeklyWrap'?wrap:null},
    fetch:async()=>({ok:true,json:async()=>data}),
    _dashCard:content=>content,_dashH:title=>title,_staleBanner:()=>'',_weeklyQuiet:()=>'',
    _myWeeklyBlock:mine=>mine.map(s=>`[${s.region}]`).join(''),
    _sigMoveRow:s=>`[${s.region}]`,_holdBlock:()=>'',_dashMore:(title,content)=>`<details>${title}${content}</details>`,
    _renderComeback:()=>{},_ackWhenVisible:()=>{},_moverRow:()=>'',esc:value=>String(value)});
  vm.runInContext(extract('function weeklyObservationCurrent(d){','function _staleBanner(d){'),ctx);
  ctx.readDuringDeploy=ctx.fetch;
  vm.runInContext(extract('async function _loadWeekly(){', '// ===== 다음 할 일'),ctx);
  await ctx._loadWeekly();
  const [first,rest]=wrap.innerHTML.split('<details>');
  assert.match(first,/\[관심A\].*\[관심B\].*\[그외1\]/s);
  assert.doesNotMatch(first,/그외2|그외3|그외4/);
  assert.match(rest,/나머지 지역 변화 3곳/);
  assert.match(rest,/그외2.*그외3.*그외4/s);
});

test('GTX evidence is opt-in, coexists with map overlays, and separates operating from construction', async () => {
  const data=JSON.parse(fs.readFileSync(path.join(__dirname,'../src/realty_signal/web/gtx-evidence.json'),'utf8'));
  const lines=[], pins=[], removed=[];
  const chain=()=>({addTo(){return this},bindTooltip(){return this},bindPopup(html){pins.push(html);return this}});
  const L={layerGroup:chain,polyline:(points,style)=>{lines.push({points,style});return chain()},circleMarker:()=>chain()};
  const pane={style:{}}, legend={style:{display:'none'},innerHTML:'',textContent:''};
  const map={_gtxLegend:legend,getPane:()=>null,createPane:()=>pane,removeLayer:layer=>removed.push(layer)};
  const attrs={}; const classes=new Set();
  const button={classList:{toggle:(c,on)=>on?classes.add(c):classes.delete(c),remove:c=>classes.delete(c)},
    setAttribute:(k,v)=>{attrs[k]=v}};
  let calls=0;
  const ctx=vm.createContext({L,fetch:async()=>{calls++;return {ok:true,json:async()=>data}}});
  vm.runInContext(extract('const _GTX_COLORS=', 'function attachOverlayControl('),ctx);
  assert.match(extract('function attachOverlayControl(', 'function initMap('),/button\[data-m\].*button\[data-gtx\]/s);
  await ctx._toggleGtx(map,button);
  assert.equal(calls,1);
  assert.equal(attrs['aria-pressed'],'true');
  assert.match(legend.innerHTML,/실제 철도 선형·도보거리/);
  assert.match(legend.innerHTML,/B 공사 중/);
  assert.equal(lines.filter(x=>!x.style.dashArray).length,2);
  assert.equal(lines.filter(x=>x.style.dashArray).length,3);
  assert.ok(pins.some(p=>p.includes('GTX-A')&&p.includes('GTX-B')&&p.includes('운행 중')&&p.includes('공사 중')));
  assert.ok(pins.some(p=>p.includes('미개통 · 운행 불가')&&p.includes('삼성역 일대')));
  assert.match(ctx._gtxPopup({...data,asof:'2025-01-01'},'서울',[data.sections[0]]),/기준일 당시 운행 중/);
  assert.match(legend.innerHTML,/좌표 © OpenStreetMap 기여자/);
  await ctx._toggleGtx(map,button);
  assert.equal(attrs['aria-pressed'],'false');
  assert.equal(legend.style.display,'none');
  assert.equal(removed.length,1);
  await ctx._toggleGtx(map,button);
  assert.equal(calls,1); // shared same-day in-browser evidence cache
});

test('inline app scripts parse and signal/listing navigation are separate tasks', () => {
  const scripts = [...html.matchAll(/<script(?:\s[^>]*)?>([\s\S]*?)<\/script>/g)].map(m => m[1]);
  scripts.filter(Boolean).forEach(script => assert.doesNotThrow(() => new vm.Script(script)));
  const navigation=extract('<nav class="tabs" aria-label="주요 메뉴">','</nav>')
    .replace(/<svg aria-hidden="true"[^>]*>.*?<\/svg>/g,'');
  assert.match(navigation, /data-group="market" onclick="switchTab\('signal'\)"[^>]*>지역 흐름<\/button>/);
  assert.match(navigation, /data-group="browse" onclick="switchTab\('all'\)"[^>]*>매물 찾기<\/button>/);
  const targets = {groupSubLabel: {}, groupSubTabs: {}, listingFocus: {style: {}}};
  const ctx = vm.createContext({document: {getElementById: id => targets[id]}, location: {hash: '#all'}});
  vm.runInContext(extract('const _GROUPS={', 'const _LOAD={'), ctx);
  assert.equal(ctx._groupOf('signal'),'market');
  assert.equal(ctx._groupOf('all'),'browse');
  ctx.renderGroupSubnav('browse', 'all');
  assert.match(targets.groupSubTabs.innerHTML, /data-sub="all"/);
  assert.doesNotMatch(targets.groupSubTabs.innerHTML, /data-sub="signal"/);
  assert.doesNotMatch(targets.groupSubTabs.innerHTML, /분석·전략|경매·재건축|data-sub="auction"|data-sub="report"/);
  ctx.renderGroupSubnav('browse', 'auction');
  assert.match(targets.groupSubTabs.innerHTML, /data-sub="all"/);
  assert.doesNotMatch(targets.groupSubTabs.innerHTML, /data-sub="auction"|data-sub="report"/);
});

test('returning to a long-lived tab checks market and visible listings at most once per 15 minutes', async () => {
  let now=1_000_000, marketChecks=0, listingChecks=0;
  const ctx=vm.createContext({
    Date:{now:()=>now}, window:{_signalAppReady:true},
    document:{visibilityState:'visible'}, location:{hash:'#all'},
    checkClientVersion(){},
    loadData:async()=>{marketChecks++;}, loadAllListings:async()=>{listingChecks++;},
  });
  vm.runInContext(extract('let _lastVisibleMarketCheck=', 'let _showHist='),ctx);
  await ctx.refreshVisibleMarket();
  await ctx.refreshVisibleMarket();
  assert.equal(marketChecks,1);
  assert.equal(listingChecks,1);
  now+=900001;
  ctx.document.visibilityState='hidden';
  await ctx.refreshVisibleMarket();
  assert.equal(marketChecks,1);
  ctx.document.visibilityState='visible';
  await ctx.refreshVisibleMarket();
  assert.equal(marketChecks,2);
  assert.equal(listingChecks,2);
  assert.match(html,/지역 신호 기준 '\+d\.asof/);
  assert.match(html,/필터 결과 '\+rows\.length/);
});

test('entering signal from another view rechecks the current market revision', async () => {
  let checks=0;
  const ctx=vm.createContext({
    window:{_signalAppReady:true}, _signalMode:'reasons',
    setSignalView(){}, renderScoreboard(){}, renderAha(){},
    loadData:async()=>{checks++;},
  });
  vm.runInContext(extract('const _LOAD={', 'function switchTab('),ctx);
  vm.runInContext('_LOAD.signal()',ctx);
  await Promise.resolve();
  assert.equal(checks,1);
  ctx.window._signalAppReady=false;
  vm.runInContext('_LOAD.signal()',ctx);
  await Promise.resolve();
  assert.equal(checks,1);
});

test('same named complex pins group only when display coordinates nearly match', () => {
  const ctx=vm.createContext({});
  vm.runInContext(extract('function _pinGroups(', 'function plotPins('),ctx);
  const items=[
    {단지명:'가상단지',지역:'노원구'}, {단지명:'가상단지',지역:'노원구'},
    {단지명:'가상단지',지역:'노원구'}, {단지명:'가상단지',지역:'강남구'}];
  const coords={0:[37.65001,127.07001],1:[37.65002,127.07002],
    2:[37.6510,127.0710],3:[37.65001,127.07001]};
  const groups=Array.from(ctx._pinGroups(items,coords),g=>Array.from(g));
  assert.deepEqual(groups,[[0,1],[2],[3]]);
});

test('redevelopment pins share an exact address only with explicit public evidence', () => {
  const ctx=vm.createContext({});
  vm.runInContext(extract('function _pinGroups(', 'function plotPins('),ctx);
  vm.runInContext(extract('function redevLocationLabel(', 'function redevFacts('),ctx);
  const items=[{단지명:'가',map_source:'shared_address'}, {단지명:'나',ref:{map_source:'shared_address'}},
    {단지명:'다',지역:'과천시'}, {단지명:'라',map_source:'shared_address'}];
  const point=[37.43,126.99];
  assert.deepEqual(Array.from(ctx._pinGroups(items,[point,point,point,[37.43001,126.99]]),
    g=>Array.from(g)),[[0,1],[2],[3]]);
  assert.match(ctx.redevLocationLabel(items[1]),/공통 주소/);
  const sameLot=items.slice(0,2).map(i=>({...i,map_source:'parcel_shared'}));
  assert.deepEqual(Array.from(ctx._pinGroups(sameLot,[point,point]),g=>Array.from(g)),[[0,1]]);
  assert.match(ctx.redevLocationLabel(sameLot[0]),/공통 지번/);
  assert.match(ctx.redevLocationLabel({ref:{map_source:'parcel'}}),/국토부 지번 기준/);
  assert.match(ctx.redevLocationLabel({map_source:'building_pair'}),/건물 주소/);
  assert.match(ctx.redevLocationLabel({map_source:'building_road'}),/도로명주소/);
  assert.match(ctx.redevLocationLabel({ref:{map_source:'public_address'}}),/공공 주소와 지번/);
  assert.match(ctx.redevLocationLabel({map_source:'road_boundary'}),/도로명주소/);
  assert.match(ctx.redevLocationLabel({map_source:'parcel_boundary'}),/지번 기준/);
  assert.match(ctx.redevLocationLabel({ref:{map_source:'footprint_register'}}),/건축물대장/);
  assert.match(ctx.redevLocationLabel({ref:{map_source:'footprint_lot'}}),/지번/);
  assert.match(ctx.redevLocationLabel({ref:{map_source:'project_parcel'}}),/고시의 대표 지번.*현재 건물 위치는 확인되지/);
  assert.match(ctx.redevLocationLabel({map_source:'footprint_attached'}),/부속지번/);
  assert.match(ctx.redevLocationLabel({map_source:'name_search'}),/단지명 검색/);
  assert.match(decodeURIComponent(ctx.redevMapLink('과천시','주공8','부림동')),/과천시 부림동 주공8/);
});

test('retired favorite region shows reselect guidance without unsafe inline region code', async () => {
  const body={innerHTML:'',querySelectorAll:()=>[]};
  const ctx=vm.createContext({
    _favs:new Set(["region:서구';alert(1)//"]),
    _favRegionIdentity:new Map([["서구';alert(1)//",{status:'needs_reselection',message:'새 구역을 직접 선택해 주세요.'}]]),
    document:{getElementById:id=>id==='favListBody'?body:null},
    fetch:async()=>({json:async()=>({items:[]})}),
    esc:s=>String(s).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c])),
    badge:s=>`[${s}]`,safeMarketSignal:()=>"BUY",
  });
  vm.runInContext(extract('async function renderFavList()', 'async function favRemove('),ctx);
  await ctx.renderFavList();
  assert.match(body.innerHTML,/새 구역을 직접 선택해 주세요/);
  assert.match(body.innerHTML,/\[HELD\]/);
  assert.doesNotMatch(body.innerHTML,/onclick="[^"]*alert\(1\)/);
  assert.match(body.innerHTML,/data-fav-region-open="서구&#39;;alert\(1\)\/\/"/);
});

test('ambiguous old region stays in records but not active favorite badges', async () => {
  const ctx=vm.createContext({
    _favs:new Set(), _favRegionIdentity:new Map(),
    fetch:async()=>({json:async()=>({favorites:[
      {kind:'region',key:'중구',region_identity:{status:'needs_reselection',message:'다시 선택'}},
      {kind:'region',key:'강남구',region_identity:{status:'ready',message:''}},
    ]})}),
  });
  vm.runInContext(extract('async function readDuringDeploy(', 'async function checkClientVersion('),ctx);
  vm.runInContext(extract('async function loadFavs()', 'async function toggleFav('),ctx);
  await ctx.loadFavs();
  assert.equal(ctx._favs.has('region:중구'),false);
  assert.equal(ctx._favs.has('region:강남구'),true);
  assert.equal(ctx._favRegionIdentity.get('중구').status,'needs_reselection');
});

test('code-key region favorite supplies current display name while old record stays separate', async () => {
  const ctx=vm.createContext({
    _favs:new Set(), _favRegionIdentity:new Map(), _favRegionKeyByName:new Map(),
    fetch:async()=>({json:async()=>({favorites:[
      {kind:'region',key:'중구',region_identity:{status:'needs_reselection',message:'다시 선택'}},
      {kind:'region',key:'kb:1114000000',region_identity:{status:'ready',name:'중구',label:'서울 · 중구'}},
    ]})}),
  });
  vm.runInContext(extract('async function readDuringDeploy(', 'async function checkClientVersion('),ctx);
  vm.runInContext(extract('async function loadFavs()', 'async function toggleFav('),ctx);
  await ctx.loadFavs();
  assert.equal(ctx._favs.has('region:중구'),true);
  assert.equal(ctx._favRegionKeyByName.get('중구'),'kb:1114000000');
  assert.equal(ctx._favRegionIdentity.get('중구').status,'needs_reselection');
  assert.equal(ctx._favRegionIdentity.get('kb:1114000000').label,'서울 · 중구');
});

test('complex star targets verified code favorite before an old name key', () => {
  const ctx=vm.createContext({_favComplexIdentity:new Map([
    ['강남구|같은단지',{status:'ready',name:'강남구'}],
    ['kb:1168000000|같은단지',{status:'ready',name:'강남구'}],
  ])});
  vm.runInContext(extract('function cxFavKey(', 'const _ambiguousLegacyComplexRegions='),ctx);
  assert.equal(ctx.cxFavKey('강남구','같은단지'),'kb:1168000000|같은단지');
});

test('old ambiguous Jung-gu can be explicitly reselected with the verified Seoul code', () => {
  const calls=[];
  const row={style:{},querySelector:selector=>({set onclick(fn){
    if(selector==='.fav') row.favoriteClick=fn;
  }})};
  const ctx=vm.createContext({
    document:{createElement:()=>row}, selected:null, _SIGC:{HELD:'#aaa'}, SIG_KO:{HELD:'보류'},
    _REGION_GRADE:{}, _favs:new Set(),
    _favRegionIdentity:new Map([['중구',{status:'needs_reselection'}]]),
    _favRegionKeyByName:new Map(), regionGrade:()=> 'HELD', previousSignal:()=>null, regionBadge:()=>'',
    badge:()=>'',gwonLabel:()=>'',esc:x=>x,
    toggleFav:(...args)=>calls.push(args),openFavList:()=>calls.push(['records']),toast:()=>{},
  });
  vm.runInContext(extract('function rowEl(', '// 전세수급·매수우위가 KB 권역'),ctx);
  ctx.rowEl({region:'중구',region_id:'kb:1114000000',group:'서울'},0);
  assert.match(row.innerHTML,/재선택/);
  assert.match(row.innerHTML,/<button type="button" class="fav" aria-label="서울 중구를 관심지역으로 재선택"/);
  row.favoriteClick({stopPropagation(){}});
  assert.deepEqual(calls,[['region','kb:1114000000','중구']]);
});

test('buyer region keeps old ambiguous name unselected until the user types a verified region', () => {
  const elements=new Map();
  const get=id=>{
    if(!elements.has(id)) elements.set(id,{value:'',checked:false,style:{},dataset:{},children:[],showModal(){}});
    return elements.get(id);
  };
  const signals=[{region:'중구',region_id:'kb:1114000000'}];
  const ctx=vm.createContext({
    document:{getElementById:get},
    _profile:{매수력:{가정:{지역:'중구'}}}, _bp:{가정:{지역:'중구'}},
    _sizeSel:{}, allSignals:signals, window:{allSignals:signals},
    bpPreview(){},
  });
  vm.runInContext(extract('function openBuyingPower()', 'let _bpTimer'),ctx);
  ctx.openBuyingPower();
  assert.equal(get('bp_region').value,'');
  assert.match(get('bp_region_help').textContent,/시·도를 확인할 수 없습니다/);
  get('bp_region').value='중구'; // 사용자가 현행 지역을 다시 입력했다.
  assert.equal(ctx._bpParams().region_code,'kb:1114000000');
});

test('buyer preview renders a verified response and shows region validation errors', async () => {
  const preview={textContent:'',innerHTML:''};
  const callbacks=[];
  const responses=[
    {ok:true,json:async()=>({ready:true,최대매수가:80000,월상환:120,필요현금:30000,
      대출:50000,LTV상한:0.7,실효LTV:0.6,규제:{},비용:{},안내:[]})},
    {ok:false,json:async()=>({detail:'지역을 다시 선택해 주세요.'})},
  ];
  const ctx=vm.createContext({
    document:{getElementById:()=>preview},
    _bpParams:()=>({capital:50000,region:'중구',region_code:'kb:1114000000'}),
    _bpRegBadge:()=>'',_eok:n=>String(n),
    URLSearchParams,clearTimeout:()=>{},setTimeout:fn=>{callbacks.push(fn);return callbacks.length;},
    fetch:async(url,opts)=>{
      assert.equal(url,'/api/buying-power/preview');
      assert.equal(opts.method,'POST');
      assert.equal(JSON.parse(opts.body).capital,50000);
      return responses.shift();
    },
  });
  vm.runInContext(extract('let _bpTimer=null', 'async function bpConfirm()'),ctx);
  ctx.bpPreview();
  await callbacks.shift()();
  assert.match(preview.innerHTML,/80000까지/);
  ctx.bpPreview();
  await callbacks.shift()();
  assert.match(preview.textContent,/지역을 다시 선택해 주세요/);
});

test('stale budget watch shows a reconfirm action instead of disappearing', async () => {
  const wrap={innerHTML:''};
  const ctx=vm.createContext({
    document:{getElementById:id=>id==='dashBudgetNewWrap'?wrap:null},
    fetch:async()=>({ok:true,json:async()=>({ready:false,reason:'reconfirm_required',
      message:'매수력을 다시 확정해 주세요.'})}),
    _dashCard:x=>x,_dashH:x=>x,
  });
  vm.runInContext(extract('async function _loadBudgetWatch()', 'async function _loadBuyingPower()'),ctx);
  await ctx._loadBudgetWatch();
  assert.match(wrap.innerHTML,/매수력을 다시 확정해 주세요/);
  assert.match(wrap.innerHTML,/openBuyingPower\(\)/);
});

test('price comparison colors only verified selected area samples, independent of locality grades', () => {
  assert.match(html, /pane\.style\.zIndex='350'/);
  assert.match(html, /choroplethPane/);
  assert.doesNotMatch(html, /pane:mode==='signal'\?'overlayPane':'tilePane'/);
  assert.doesNotMatch(html, /id="signalModeMap"/);
  const price=html.split('id="view-undervalued"')[1].split('id="view-presale"')[0];
  const signal=html.split('id="view-signal"')[1].split('id="view-all"')[0];
  assert.match(price, /id="sigMap"/);
  assert.doesNotMatch(signal, /id="sigMap"/);
  const ctx=vm.createContext({
    document:{getElementById:id=>({rpcRegionA:{value:'kb:1168000000'},rpcRegionB:{value:'kb:1126000000'}}[id]||null)},
    _rpcMapPrices:{'kb:1168000000':{status:'ready',count:8,median_manwon:80000,area:84},
      'kb:1126000000':{status:'insufficient_sample',count:2,area:84}},
    _geoRow:(lut,name,code)=>{
      const row=lut&&lut[name];
      return row&&code&&row.region_id===`kb:${code}00000`?row:null;
    },
  });
  vm.runInContext(extract('const _GRADE_FILL=', 'function _choTip'), ctx);
  const expensive=ctx._choStyle('grade','강남',{강남:{급지:'A',region_id:'kb:1168000000'}},'11',null,'11680');
  const cheap=ctx._choStyle('grade','중랑',{중랑:{급지:'E',region_id:'kb:1126000000'}},'11',null,'11260');
  const missing=ctx._choStyle('grade','없는구',{},'11',null,'11000');
  assert.equal(expensive.fillColor, '#1e3a8a');
  assert.equal(cheap.fillColor, '#dbeafe');
  assert.notEqual(expensive.fillColor, cheap.fillColor);
  assert.equal(missing.fillColor, '#e2e8f0');
  assert.ok(expensive.fillOpacity>=0.7);
  const selected=ctx._choStyle('compare','강남',{},'11',null,'11680');
  const thin=ctx._choStyle('compare','중랑',{},'11',null,'11260');
  const other=ctx._choStyle('compare','마포',{},'11',null,'11440');
  assert.equal(selected.fillColor,'#1d4ed8');
  assert.equal(thin.fillColor,'#e2e8f0');
  assert.equal(thin.weight,3,'selected but insufficient sample stays outlined');
  assert.equal(other.fillColor,'#e2e8f0');
});

test('all maps use an attributed keyless fallback instead of watermarked CARTO tiles', () => {
  const ctx=vm.createContext({L:{tileLayer:(url,options)=>({url,options})}});
  vm.runInContext(extract('// 공용 지도 타일', '// ===== 지도 오버레이'),ctx);
  const fallback=ctx._mapTile();
  assert.match(fallback.url,/^https:\/\/tile\.openstreetmap\.org\//);
  assert.match(fallback.options.attribution,/OpenStreetMap contributors/);
  vm.runInContext('_mapCfg={vworld:"synthetic-key"}',ctx);
  const configured=ctx._mapTile();
  assert.match(configured.url,/api\.vworld\.kr/);
  assert.match(configured.options.attribution,/VWorld/);
  assert.doesNotMatch(html,/basemaps\.cartocdn\.com/);
  for(const id of ['uvMap','sigMap','myMap'])
    assert.match(html,new RegExp(`${id}=L\\.map\\(el,\\{attributionControl:true`));
});

test('grouped map pins keep per-listing selection and one marker per group', () => {
  const layers=new Set(), made=[];
  const map={removeLayer:m=>layers.delete(m),hasLayer:m=>layers.has(m),invalidateSize(){}};
  const st={map,markers:{},sel:null};
  const ctx=vm.createContext({_ms:{test:st},initMap:()=>st,setTimeout(){},esc:s=>String(s),_eok:v=>String(v),
    selectMsRow(){},L:{divIcon:o=>o,DomEvent:{stopPropagation(){}},marker:(coord,opts)=>{
      const marker={coord,opts,events:{},bindPopup(html,options){this.popup=html;this.popupOptions=options;return this;},
        on(name,fn){this.events[name]=fn;return this;},addTo(){layers.add(this);return this;}};
      made.push(marker);return marker;
    }}});
  vm.runInContext(extract('function _pinGroups(', '// 핀 포커스:'),ctx);
  const items=[{단지명:'가상단지',지역:'노원구',유형:'일반매물',총액:50000},
    {단지명:'가상단지',지역:'노원구',유형:'일반매물',총액:49000},
    {단지명:'다른단지',지역:'노원구',유형:'급매',총액:51000}];
  ctx.plotPins('test',items,{0:[37.65,127.07],1:[37.65,127.07],2:[37.66,127.08]},
    {label:x=>x.단지명},{keepView:true});
  assert.equal(made.length,2);
  assert.equal(st.markers[0],st.markers[1]);
  assert.notEqual(st.markers[0],st.markers[2]);
  assert.match(st.markers[0].popup,/2개 매물/);
  assert.equal(layers.size,2);
  ctx.plotPins('laMap',items,{0:[37.65,127.07],1:[37.65,127.07],2:[37.66,127.08]},
    {label:x=>x.단지명},{keepView:true});
  for(const pin of [st.markers[0],st.markers[2]])assert.ok(pin.popupOptions.autoPanPaddingTopLeft[1]>=80);
  const general=[{단지명:'가상단지',지역:'노원구',호가:75000,평형:25.7},
    {단지명:'가상단지',지역:'노원구',호가:74000,평형:25.7}];
  ctx.plotPins('test',general,{0:[37.65,127.07],1:[37.65,127.07]},
    {label:x=>x.단지명,popupKind:'일반매물',popupPrice:x=>x.호가},{keepView:true});
  assert.match(st.markers[0].popup,/일반매물 · 75000 · 25.7평/);
  assert.doesNotMatch(st.markers[0].popup,/가격 미확인/);
});

test('first listing map fit settles before viewport filtering', () => {
  const layers=new Set(), events=[];
  const map={removeLayer:m=>layers.delete(m),hasLayer:m=>layers.has(m),
    invalidateSize:opts=>events.push(['size',opts]),
    fitBounds:(_bounds,opts)=>events.push(['fit',opts])};
  const st={map,markers:{},sel:null};
  const ctx=vm.createContext({_ms:{test:st},initMap:()=>st,setTimeout(){},esc:String,_eok:String,
    selectMsRow(){},L:{divIcon:o=>o,DomEvent:{stopPropagation(){}},
      featureGroup:()=>({getBounds:()=>({pad(){return this;}})}),
      marker:()=>({bindPopup(){return this;},on(){return this;},addTo(){layers.add(this);return this;}})}});
  vm.runInContext(extract('function _pinGroups(', '// 핀 포커스:'),ctx);
  ctx.plotPins('test',[{단지명:'테스트',지역:'서울 중구'}],{0:[37.56,126.99]},
    {label:x=>x.단지명});
  assert.deepEqual(events.map(row=>row[0]),['size','fit']);
  assert.equal(events[1][1].animate,false);
});

test('a selected redevelopment pin survives revealing a hidden, clustered mobile map', async () => {
  const calls=[], pt=[37.4358,126.99897];
  const mk={getLatLng:()=>pt,getElement:()=>null,openPopup(){calls.push('open');}};
  const canvas={offsetWidth:0};
  const st={map:{getContainer:()=>canvas,getZoom:()=>9,invalidateSize(){},
    fitBounds(){assert.fail('must not fit all listings before restoring the selection');},
    setView:(p,z,options)=>calls.push([p,z,options.animate])},
    clusterLayer:{hasLayer:()=>true,zoomToShowLayer:()=>assert.fail('cluster races popup')},
    items:[{유형:'재건축'}],coords:{0:pt},markers:{0:mk},fitWhenVisible:true,_selectionGen:2};
  const ctx=vm.createContext({_ms:{laMap:st},requestAnimationFrame:cb=>cb(),
    document:{getElementById:id=>id==='laResults'?{classList:{toggle:()=>true,contains:()=>true}}:
      {setAttribute(){}}}});
  vm.runInContext(extract('function fitListingMap(', 'function applyViewportFilter('),ctx);
  vm.runInContext(extract('async function _focusPinOnly(', 'async function focusPin('),ctx);
  await ctx._focusPinOnly('laMap',0,2);
  assert.equal(st.sel,0);
  assert.deepEqual(calls,[]);
  canvas.offsetWidth=340;
  ctx.toggleSaleMap();
  assert.equal(st.fitWhenVisible,false);
  assert.deepEqual(calls,[[pt,16,false],'open']);
});

test('dense listing maps cluster nearby pins without breaking viewport filtering or row focus', async () => {
  const layers=new Set(), clusters=[];
  const map={addLayer:m=>layers.add(m),removeLayer:m=>layers.delete(m),hasLayer:m=>layers.has(m),
    getBounds:()=>({contains:c=>c[0]<37.4}),invalidateSize(){}};
  const st={map,markers:{},sel:null};
  const ctx=vm.createContext({_ms:{test:st},initMap:()=>st,setTimeout(){},esc:s=>String(s),_eok:v=>String(v),
    _boundsKey:()=> 'test-bounds',
    renderMsList(){},hideMapCta(){},L:{divIcon:o=>o,latLng:(...c)=>c,DomEvent:{stopPropagation(){}},
      marker:(coord,opts)=>({coord,opts,events:{},bindPopup(){return this;},on(name,fn){this.events[name]=fn;return this;},
        getLatLng(){return coord;},addTo(map){map.addLayer(this);return this;},
        openPopup(){this.opened=true;},getElement(){return null;}}),
      markerClusterGroup:options=>{const members=new Set();const cluster={members,options,
        addLayers:ms=>ms.forEach(m=>members.add(m)),addLayer:m=>members.add(m),removeLayer:m=>members.delete(m),
        hasLayer:m=>members.has(m),zoomToShowLayer:(m,cb)=>{assert(members.has(m));cb();}};
        clusters.push(cluster);return cluster;}}});
  vm.runInContext(extract('function applyViewportFilter(', 'async function selectMsRow('),ctx);
  vm.runInContext(extract('function _pinGroups(', '// 핀 포커스:'),ctx);
  vm.runInContext(extract('async function _focusPinOnly(', 'async function focusPin('),ctx);
  const items=Array.from({length:81},(_,i)=>({단지명:`단지${i}`,지역:'시험구'}));
  const coords=Object.fromEntries(items.map((_,i)=>[i,[37+i/100,127]]));
  ctx.plotPins('test',items,coords,{label:x=>x.단지명},{keepView:true});
  assert.equal(clusters.length,1);
  assert.equal(clusters[0].members.size,81);
  assert.equal(layers.size,1,'cluster layer replaces individual map markers');
  ctx.applyViewportFilter('test',{lock:true});
  assert.equal(clusters[0].members.size,40);
  st._selectionGen=1;
  await ctx._focusPinOnly('test',0,1);
  assert.equal(st.sel,0);
  assert.equal(st.markers[0].opened,true);
  assert.equal(clusters[0].members.size,40);
  st._vpLocked=false;
  ctx.plotPins('laMap',[...items,items[0]],{...coords,81:coords[0]},{label:x=>x.단지명},{keepView:true});
  const {members,options}=st.clusterLayer;
  assert.equal(members.size,81);
  const icon=options.iconCreateFunction({getAllChildMarkers:()=>[...members]});
  assert.match(icon.html,/매물 82건/,'grouped pins count listings, not coordinates');
  assert.strictEqual(st.markers[0],st.markers[81]);

  const selected=[], popup={};
  ctx.selectMsRow=(mapId,i)=>selected.push([mapId,i]);
  const shared=[{단지명:'극동1',잠재력:65},{단지명:'극동2',잠재력:60}]
    .map(row=>({...row,map_source:'shared_address'}));
  ctx.plotPins('rdCandMap',shared,{0:coords[0],1:coords[0]},{label:x=>x.단지명},{keepView:true});
  assert.strictEqual(st.markers[0],st.markers[1]);
  st.markers[0].events.popupopen({popup:{getElement:()=>popup}});
  // Each selection can replace every button inside the same Leaflet popup.
  const press=index=>popup.onclick({target:{closest:()=>({dataset:{listingI:String(index)}})}});
  press(0);press(1);press(0);press(9);
  assert.deepEqual(selected,[['rdCandMap',0],['rdCandMap',1],['rdCandMap',0]]);
  st.markers={};
  press(1);
  assert.equal(selected.length,3);
});

test('general listing status distinguishes personal-only, source failure, and limited coverage', () => {
  const ctx = vm.createContext({});
  vm.runInContext(extract('function generalStatusText(data){', 'async function loadGeneralListings('), ctx);
  assert.match(ctx.generalStatusText({state:'personal_only'}), /개인 계정/);
  assert.match(ctx.generalStatusText({state:'identity_unverified'}), /시·도 출처를 확인할 수 없어/);
  assert.match(ctx.generalStatusText({state:'failed',listings:[],refresh:{error:'timeout'}}), /0건이라는 뜻이 아닙니다/);
  const text = ctx.generalStatusText({state:'partial',listings:[{}],regions:['노원구'],
    last_success_at:1,refresh:{limited_regions:['노원구'],failed_requests:0}});
  assert.match(text, /전체 매물 아님/);
  const complete = ctx.generalStatusText({state:'ready',listings:[{}],regions:['성남시 수정구'],
    refresh:{zero_price_excluded:1,interrupted_regions:[]}});
  assert.match(complete, /호가 0원 광고 1건 제외/);
  assert.doesNotMatch(complete, /일부 수집|실패/);
});

test('general listings reuse the same-day map and explicit refresh bypasses cache', async () => {
  const calls = [], nodes = new Map(), map = {invalidateSize: () => calls.push('resize')};
  const ctx = vm.createContext({
    _hbList: [], _hbLoadedAt: 0, _ms: {hbMap: {map}},
    _listingCacheFresh: at => at > 0, _reuseListingMap: () => map.invalidateSize(),
    document: {getElementById: id => {
      if (!nodes.has(id)) nodes.set(id, {textContent: '', disabled: false});
      return nodes.get(id);
    }},
    fetch: async url => {calls.push(url); return {ok:true, json:async()=>({state:'ready', listings:[{단지명:'시험단지'}], regions:['노원구']})};},
    generalStatusText: () => '1건', mapSplit: (_list,_map,_rows,opt) => {
      assert.equal(opt.geoq({지역:'노원구',단지명:'시험단지',location_conflict:true}), null);
      calls.push('render');
    },
  });
  vm.runInContext(extract('async function loadGeneralListings(', 'async function refreshGeneralListings('), ctx);
  await ctx.loadGeneralListings();
  await ctx.loadGeneralListings();
  await ctx.loadGeneralListings(true);
  assert.deepEqual(calls, ['/api/general-listings','render','resize','/api/general-listings','render']);
});

test('market snapshot revalidates date and guard revision without refetching stable data', async () => {
  const calls = [], saved = new Map(), elements = new Map();
  const payload = {
    '/api/meta': {last_date:'2026-09-29'},
    '/api/signals': [{region:'노원구',signal:'BUY'}],
    '/api/regime': {}, '/api/macro': {},
  };
  const ctx = vm.createContext({
    _CLIENT_VERSION:'first', meta:null, allSignals:[], selected:null, active:new Set(['BUY']),
    activeGrade:new Set(['A','B','C','D','E']), _favRegionKeyByName:new Map(), window:{},
    regionGrade:r=>r?.display_signal||r?.signal||'HELD',
    localStorage:{getItem:k=>saved.get(k)||null,setItem:(k,v)=>saved.set(k,v)},
    document:{getElementById:id=>{
      if(!elements.has(id)) elements.set(id,{style:{},textContent:'',innerHTML:'',value:''});
      return elements.get(id);
    }},
    fetch:async url=>{calls.push(url); return {ok:true,json:async()=>payload[url]};},
    renderZoneLegend(){}, renderList(){}, selectRegion:region=>calls.push('select:'+region),
  });
  vm.runInContext(extract('async function readDuringDeploy(', 'async function checkClientVersion('),ctx);
  vm.runInContext(extract('const _MARKET_CACHE_KEY=', 'let _showHist='), ctx);
  await ctx.loadData();
  assert.deepEqual(calls.slice(0,4), ['/api/meta','/api/signals','/api/regime','/api/macro']);
  await ctx.loadData();
  assert.deepEqual(calls.filter(x=>x.startsWith('/api/')).slice(4), ['/api/meta']);
  payload['/api/meta']={...payload['/api/meta'],last_date:'2026-09-30'};
  await ctx.loadData();
  assert.deepEqual(calls.filter(x=>x.startsWith('/api/')).slice(5), ['/api/meta','/api/meta','/api/signals','/api/regime','/api/macro']);
  assert.equal(elements.get('dateTxt').textContent,'KB 기준 2026-09-30');
  payload['/api/meta']={...payload['/api/meta'],signal_guard_version:'v3'};
  await ctx.loadData();
  assert.equal(calls.filter(x=>x.startsWith('/api/')).length,15);
  await ctx.loadData(true);
  assert.equal(calls.filter(x=>x.startsWith('/api/')).length,19);
  payload['/api/meta']={...payload['/api/meta'],rotation_revision:'new-prices'};
  await ctx.loadData();
  assert.deepEqual(calls.filter(x=>x.startsWith('/api/')).slice(19), ['/api/meta','/api/meta','/api/signals','/api/regime','/api/macro']);
  let refreshed=0;
  ctx.document.body={classList:{contains:name=>name==='tab-dashboard'}};
  ctx.renderMarketBrief=()=>{};
  ctx.loadDashboard=()=>refreshed++;
  payload['/api/meta']={...payload['/api/meta'],kb_revision:123};
  await ctx.loadData();
  assert.equal(refreshed,1);
  await ctx.loadData();
  assert.equal(refreshed,1);
  payload['/api/meta']={...payload['/api/meta'],last_date:'2026-10-05'};
  await ctx.loadData();
  assert.equal(refreshed,2);
  const key=[...saved.keys()][0];
  const old=JSON.parse(saved.get(key));
  delete old.clientVersion;
  saved.set(key,JSON.stringify(old));
  assert.equal(ctx._marketCached(),null,'never paint a legacy snapshot on an upgraded client');
  await ctx.loadData();
  assert.equal(ctx._marketCached().clientVersion,'first');
  ctx._CLIENT_VERSION='next';
  payload['/api/signals']=[{region:'노원구',signal:'WATCH',watch_detail:{code:'cooling'}}];
  assert.equal(ctx._marketCached(),null);
  const before=calls.length;
  await ctx.loadData();
  assert.equal(ctx.allSignals[0].watch_detail.code,'cooling');
  await ctx.loadData();
  assert.deepEqual(calls.slice(before).filter(x=>x==='/api/signals'),['/api/signals']);
});

test('only transient read errors retry with bounded backoff while the same view is still visible', async () => {
  let calls=0, status=502, current=true;
  const ctx=vm.createContext({
    document:{visibilityState:'visible'},setTimeout:fn=>fn(),
    fetch:async()=>{calls++;return {status};},
  });
  vm.runInContext(extract('async function readDuringDeploy(', 'async function checkClientVersion('),ctx);
  const originalFetch=ctx.fetch;
  for(const [code,headers] of [[503,{'content-type':'application/json'}],[502,{'retry-after':'30'}]]){
    calls=0;
    ctx.fetch=async()=>{calls++;return {status:code,headers:{get:k=>headers[k]}};};
    assert.equal((await ctx.readDuringDeploy('/api/client-version')).status,code);
    assert.equal(calls,1);
  }
  ctx.fetch=originalFetch;
  for (status of [200,400,401,403,404,429,500,502,503,504]){
    calls=0;
    await ctx.readDuringDeploy('/api/client-version',()=>current);
    assert.equal(calls,[502,503,504].includes(status)?4:1);
  }
  {
    let attempts=0;
    const original=ctx.fetch;
    ctx.fetch=async (url, options)=>{
      assert.equal(options.method,undefined);
      if(++attempts<3)throw new TypeError("network interrupted");
      return {status:200};
    };
    assert.equal((await ctx.readDuringDeploy('/api/auth/me')).status,200);
    assert.equal(attempts,3);
    ctx.fetch=async()=>{throw Object.assign(new Error('cancel'),{name:'AbortError'});};
    await assert.rejects(ctx.readDuringDeploy('/api/meta'),/cancel/);
    ctx.fetch=original;
  }
  current=false;calls=0;
  await ctx.readDuringDeploy('/api/client-version',()=>current);
  assert.equal(calls,1);
  current=true;ctx.document.visibilityState='hidden';calls=0;
  await ctx.readDuringDeploy('/api/client-version',()=>current);
  assert.equal(calls,1);
});

test('long-lived tabs warn about a new UI revision without auto-reloading or losing the current screen', async () => {
  assert.match(html, /name="signal-apt-client-version" content="__SIGNAL_APT_CLIENT_VERSION__"/);
  assert.match(html, /id="clientUpdateBanner" role="alert" hidden/);
  const calls=[], banner={hidden:true};
  let now=100000, serverVersion='old', reloads=0;
  const ctx=vm.createContext({
    Date:{now:()=>now}, window:{_signalAppReady:true},
    document:{visibilityState:'visible',querySelector:()=>({content:'old'}),getElementById:()=>banner},
    location:{reload:()=>reloads++},
    fetch:async url=>{calls.push(url);return {ok:true,json:async()=>({client_version:serverVersion})};},
  });
  vm.runInContext(extract('const _CLIENT_VERSION=', 'const _MARKET_CACHE_KEY='),ctx);
  await ctx.checkClientVersion();
  assert.equal(banner.hidden,true);
  assert.deepEqual(calls,['/api/client-version']);
  serverVersion='new';
  await ctx.checkClientVersion();
  assert.equal(calls.length,1); // tab switches in the same minute do not flood the endpoint
  now+=61000;
  await ctx.checkClientVersion();
  assert.equal(banner.hidden,false);
  assert.equal(reloads,0); // refresh remains a deliberate user action
  await ctx.checkClientVersion();
  assert.equal(calls.length,2);
  assert.match(extract('function switchTab(', 'const _ROUTES='), /checkClientVersion\(\)/);
  assert.match(extract('async function refreshVisibleMarket(', 'let _showHist='), /checkClientVersion\(\)/);
});

test('first signal report opens a verified visible favorite before the global top grade', () => {
  const inputs={search:{value:''},groupFilter:{value:''}};
  const ctx=vm.createContext({
    allSignals:[
      {region:'강북구',group:'서울',display_signal:'STRONG_BUY',assessment_status:'ready'},
      {region:'노원구',group:'서울',display_signal:'BUY',assessment_status:'ready'},
      {region:'중구',group:'서울',display_signal:'HELD',assessment_status:'held'},
    ],
    active:new Set(['STRONG_BUY','BUY','HELD']), activeGrade:new Set(['A','B','C','D','E']),
    _favRegionKeyByName:new Map([['노원구','kb:1135000000']]),
    document:{getElementById:id=>inputs[id]},
    regionGrade:r=>r.assessment_status==='ready'?r.display_signal:'HELD',
  });
  vm.runInContext(extract('function _defaultSignalRegion(){', 'function _applyMarketData('),ctx);
  assert.equal(ctx._defaultSignalRegion(),'노원구');
  inputs.search.value='강북';
  assert.equal(ctx._defaultSignalRegion(),'강북구');
  inputs.search.value='';
  ctx._favRegionKeyByName=new Map([['중구','kb:1114000000']]);
  assert.equal(ctx._defaultSignalRegion(),'중구');
  ctx.active.delete('HELD');
  assert.equal(ctx._defaultSignalRegion(),'강북구');
  ctx._favRegionKeyByName=new Map([['사라진 지역','kb:9999900000']]);
  assert.equal(ctx._defaultSignalRegion(),'강북구');
});

test('signal filter button says which conditions are excluded, not selected', () => {
  const button={innerHTML:'',attributes:{},setAttribute(k,v){this.attributes[k]=v;}};
  const ctx=vm.createContext({
    SIGNALS:['STRONG_BUY','BUY','WATCH','NEUTRAL','SELL_RISK','HELD'],
    active:new Set(['STRONG_BUY','BUY','WATCH','SELL_RISK','HELD']),
    activeGrade:new Set(['A','B','C','D','E']), _filtersOpen:false,
    document:{getElementById:()=>button},
  });
  vm.runInContext(extract('function updateFilterToggleLabel(){', 'function renderFilters(){'),ctx);
  ctx.updateFilterToggleLabel();
  assert.match(button.innerHTML,/제외 1개/);
  assert.doesNotMatch(button.innerHTML,/1개 골라 둠/);
  assert.equal(button.attributes['aria-expanded'],'false');
});

test('stale weekly observations do not appear as this week signal changes', async () => {
  const wrap = {innerHTML:''}, events = [];
  let payload = {ready:true, current_check_ready:true, as_of:'2026-09-21', stale_days:12,
    mine:[], rest:[], movers:[], totals:{regions:20,up:1,down:4}, holds:[]};
  const ctx = vm.createContext({
    document:{getElementById:()=>wrap},
    fetch:async()=>({ok:true,json:async()=>payload}),
    _dashCard:x=>x, _dashH:x=>x, _dashMore:(label,x)=>label+x,
    _weeklyQuiet:x=>x, _myWeeklyBlock:()=>'', _holdBlock:()=>'',
    _renderComeback:()=>events.push('comeback'),
    _ackWhenVisible:()=>events.push('seen'),
    esc:x=>String(x),
  });
  vm.runInContext(extract('function weeklyObservationCurrent(d){', 'function _moverRow(m){'),ctx);
  ctx.readDuringDeploy=ctx.fetch;
  vm.runInContext(extract('async function _loadWeekly(){', '// ===== 다음 할 일'),ctx);
  await ctx._loadWeekly();
  assert.match(wrap.innerHTML,/주간 변화 확인 보류/);
  assert.match(wrap.innerHTML,/KB 관측 기준일이 12일 전/);
  assert.doesNotMatch(wrap.innerHTML,/등급 변화 <b>5곳/);
  assert.deepEqual(events,[]);
  payload={...payload,as_of:'2026-09-28',stale_days:5};
  await ctx._loadWeekly();
  assert.match(wrap.innerHTML,/등급 변화 없음/);
  assert.deepEqual(events,['comeback','seen']);
});

test('regional browsing can show issued grades without changing actionable signals', () => {
  const ctx=vm.createContext({meta:{last_date:'2026-12-07'},esc:String});
  vm.runInContext(extract('const SIG_KO=', 'const won ='),ctx);
  const p={grade:'BUY',asof:'2026-12-07',region_id:'kb:1114000000',assessment_id:'issued'};
  const r={region_id:p.region_id,display_signal:'HELD',assessment_status:'held',
    risk_flags:['source_stale'],last_published:p};
  ctx.row=r;
  assert.equal(vm.runInContext('displaySignal(row)',ctx),'HELD');
  assert.equal(ctx.regionGrade(r),'BUY');
  assert.match(ctx.regionBadge(r),/2026-12-07 기준.*직전 매수/);
  for(const change of [{region_id:'kb:2811000000'},{last_published:null},
    {risk_flags:['source_stale','price_direction_conflict']},{last_published:{...p,grade:'__proto__'}}]){
    assert.equal(ctx.regionGrade({...r,...change}),'HELD');
  }
  ctx.meta.last_date='2026-12-14';
  assert.equal(ctx.regionGrade(r),'HELD');
  assert.equal(ctx.regionGrade({...r,assessment_status:'ready',display_signal:'WATCH'}),'WATCH');
});

test('watch details are readable but do not become actionable or cross an identity boundary', () => {
  const ctx=vm.createContext({meta:{last_date:'2026-12-14'},esc:String});
  vm.runInContext(extract('const SIG_KO=', 'const won =')+
    extract('function briefExplanation(row)', 'async function showDistrictAsks('),ctx);
  const region_id='kb:1114000000', asof='2026-12-14';
  for(const [code,title] of Object.entries({near:'매수 근접',cooling:'상승세 둔화',decline:'하락 경계',neutral:'중립 관망'})){
    const watch_detail={code,reason:'최근 4주 근거'};
    const region={region_id,asof,assessment_status:'ready',display_signal:'WATCH',watch_detail};
    assert.equal(ctx.regionGrade(region),'WATCH');
    assert.ok(ctx.regionBadge(region).includes(title));
    assert.match(ctx.briefExplanation(region),/최근 4주 근거/);
    const stale={...region,assessment_status:'held',display_signal:'HELD',risk_flags:['source_stale'],
      last_published:{region_id,asof,grade:'WATCH',assessment_id:'old',watch_detail}};
    assert.ok(ctx.regionBadge(stale,true).includes(title));
    assert.ok(!ctx.regionBadge({...stale,region_id:'kb:4111000000'}).includes(title));
    const r={시그널:'WATCH',지역코드:'11140',asof,region_signal:{region_id,grade:'WATCH',watch_code:code,asof,previous:false}};
    assert.ok(ctx.listingSignalHtml(r).includes(title));
    assert.equal(ctx.isListingBuy(r),false);
    assert.equal(ctx.groupSignalHtml([r,{...r,region_signal:{...r.region_signal,watch_code:null}}]),'');
  }
  assert.equal(ctx.gradeText('WATCH','__proto__'),'관망');
  assert.equal(ctx.gradeText('BUY','near'),'매수');
});

test('listing buy filter follows only dated KB references for the same region and stale-only holds', () => {
  const ctx=vm.createContext({esc:String});
  vm.runInContext(extract('const SIG_KO=', 'const won ='),ctx);
  const s={grade:'BUY',previous:true,asof:'2026-12-07',region_id:'kb:1114000000'};
  const row={region_signal:s,지역코드:'11140',시그널:'HELD',지역신호보류사유:'source_stale',asof:s.asof};
  assert.match(ctx.listingSignalHtml(row),/직전 매수.*KB 2026-12-07 기준/);
  Object.assign(ctx,{_laBuyOnly:true,_mtBuyOnly:true,_mtGradeSet:new Set(['A','B','C','D','E']),_mtSelectedRegions:()=>[]});
  vm.runInContext(extract('function _mtPass(', 'function renderMtFilter('),ctx);
  const passes=(r,host='laMtFilter')=>ctx._mtPass(r.시그널,'A',r,host);
  assert.equal(passes(row),true);
  assert.equal(passes({...row,region_signal:{...s,grade:'STRONG_BUY'}}),true);
  assert.equal(passes({...row,region_signal:{...s,grade:'WATCH'}}),false);
  assert.equal(passes({...row,region_signal:null}),false);
  assert.equal(passes({...row,시그널:undefined}),false);
  assert.equal(passes(row,'psMtFilter'),false);
  ctx._mtBuyOnly=false;
  assert.equal(passes({...row,region_signal:null}),false,'other menus must not change the listing filter');
  assert.equal(passes(row,'psMtFilter'),true);
  assert.equal(passes({시그널:'BUY'}),true);
  assert.equal(row.시그널,'HELD');
  for(const change of [{지역코드:'11350'},{지역신호보류사유:'market_inputs_missing'},{asof:'2026-12-14'},
    {source_conflict:true},{지역식별상태:'held'},{region_signal:{...s,grade:'toString'}},{시그널:'BUY'}]){
    assert.equal(ctx.listingSignalHtml({...row,...change}),'');
    assert.equal(passes({...row,...change}),false,JSON.stringify(change));
  }
  const fresh={...row,시그널:'WATCH',지역신호보류사유:null,region_signal:{...s,previous:false,grade:'WATCH'}};
  assert.match(ctx.listingSignalHtml(fresh),/지역 · 관망/);
  assert.equal(ctx.groupSignalHtml([row,fresh]),'');
  assert.equal(ctx.groupSignalHtml([row,{...row,region_signal:{...s,grade:'WATCH'}}]),'');
});

test('KB release day distinguishes a checked, partial and failed publication', () => {
  const ctx=vm.createContext({esc:String});
  vm.runInContext(extract('function weeklyObservationCurrent(d){','function _moverRow(m){'),ctx);
  const stale={as_of:'2026-12-07',stale_days:11,kb_window:{asof:'2026-12-07',current:false}};
  const banner=state=>ctx._staleBanner({...stale,publication:{state,checked_kst:'12.18 00:39'}});
  assert.match(banner('waiting'),/발표 대기.*12.18 00:39.*30분/);
  assert.match(banner('partial'),/기준일.*이전 기록/);
  assert.match(banner('failed'),/수집 실패.*15분/);
  assert.doesNotMatch(banner('failed'),/발표 대기/);
  assert.equal(ctx._staleBanner({...stale,kb_window:{asof:stale.as_of,current:true}}),'');
});

test('raw weekly BUY is historical when current safety assessment is held', async () => {
  const wrap={innerHTML:''};
  const change={region:'노원구',from:'WATCH',to:'BUY',from_ko:'관망',to_ko:'매수',up:true,current_verified:false};
  const ctx=vm.createContext({
    document:{getElementById:()=>wrap},
    fetch:async()=>({ok:true,json:async()=>({ready:true,current_check_ready:true,as_of:'2026-09-28',stale_days:5,
      mine:[change],rest:[],movers:[],totals:{regions:1,up:1,down:0},holds:[]})}),
    _dashCard:x=>x,_dashH:x=>x,_dashMore:(label,x)=>label+x,
    _weeklyQuiet:x=>x,_myWeeklyBlock:()=>'',_holdBlock:()=>'',_renderComeback:()=>{},
    _ackWhenVisible:()=>{},esc:x=>String(x),
    _sigMoveRow:()=>'<div>과거 계산 비교 · 현재 판정 확인 필요</div>',
  });
  vm.runInContext(extract('function weeklyObservationCurrent(d){','function _moverRow(m){'),ctx);
  ctx.readDuringDeploy=ctx.fetch;
  vm.runInContext(extract('async function _loadWeekly(){','// ===== 다음 할 일'),ctx);
  await ctx._loadWeekly();
  assert.match(wrap.innerHTML,/현재 등급 변화 확인 필요/);
  assert.match(wrap.innerHTML,/과거 계산 비교/);
  assert.doesNotMatch(wrap.innerHTML,/현재 판정으로 확인된 등급 변화 <b>1곳/);
});

test('comeback history never turns held raw BUY into current buying advice', () => {
  const el={innerHTML:''};
  const ctx=vm.createContext({
    document:{getElementById:()=>el},
    _dashCard:x=>x,_dashMore:(label,x)=>label+x,
    _buyerChip:b=>b?`BUYER ADVICE ${b.why}`:'',
    esc:x=>String(x??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c])),
  });
  vm.runInContext(extract('function _renderComeback(d){', '/** 곧 바뀔 수 있는 동네 워치'),ctx);
  const changed={region:"악성' onclick='alert(1)",from_ko:'관망',to_ko:'강력매수',up:true,
    from:'WATCH',to:'STRONG_BUY',steps:1,path:[],current_verified:false,
    buyer:{why:'선택지가 줄기 전에 확인'}};
  const comeback={ready:true,quiet:false,weeks:4,as_of:'2026-09-28',prev_as_of:'2026-08-31',
    totals:{regions:1,up:1,down:0},mine:[changed],rest:[],rest_total:0};
  ctx._renderComeback({comeback});
  assert.match(el.innerHTML,/당시 강력매수/);
  assert.match(el.innerHTML,/과거 계산 · 현재 판정 확인 필요/);
  assert.doesNotMatch(el.innerHTML,/BUYER ADVICE|선택지가 줄기 전에/);
  assert.doesNotMatch(el.innerHTML,/onclick='alert/);
  changed.current_verified=true;
  ctx._renderComeback({comeback});
  assert.match(el.innerHTML,/BUYER ADVICE/);
  assert.doesNotMatch(el.innerHTML,/당시 강력매수/);
});

test('opening quicksale reaches both APIs and renders', async () => {
  const calls = [], status = {}, region = {options: [0, 1]};
  const ctx = vm.createContext({
    document: {getElementById: id => id === 'qsRegion' ? region : status},
    fetch: async url => {calls.push(url); return {json: async () => ({ready: true, listings: []})};},
    _qsMode: '급매', _qsLoadedAt: 0, _qsData: {급매:null,찐매물:null},
    _listingCacheFresh: () => false,
    qsStatusText: () => '0건', renderQuicksale: () => calls.push('render'),
  });
  vm.runInContext(extract('async function loadQuicksale(', 'async function refreshQuicksale('), ctx);
  await ctx.loadQuicksale();
  assert.deepEqual(calls, ['/api/quicksale', '/api/certified', 'render']);
  assert.equal(status.textContent, '0건');
});

test('quicksale status separates verified empty from upstream failure', () => {
  const ctx = vm.createContext({});
  vm.runInContext(extract('function qsStatusText(data){', 'function qsMode(mode){'), ctx);
  const zero = {ready: true, state: 'empty', listings: [], regions: ['노원구'], last_success_at: 1};
  assert.match(ctx.qsStatusText(zero), /해당 매물 없음/);
  assert.match(ctx.qsStatusText({ready: false, state: 'failed', listings: [], refresh: {error: 'timeout'}}), /0건으로 판단할 수 없습니다/);
  assert.match(ctx.qsStatusText({...zero, state: 'partial_empty', refresh: {failed_requests: 1}}), /0건 확정 불가/);
  assert.match(ctx.qsStatusText({...zero, refresh: {signal_context: 'unavailable'}}), /지역 시그널 미확인/);
  assert.match(ctx.qsStatusText({...zero, state: 'identity_unverified'}), /시·도 출처를 확인할 수 없어/);
});

test('radar card never borrows a region badge after source province mismatch', () => {
  const ctx = vm.createContext({safeMarketSignal: () => 'STRONG_BUY'});
  vm.runInContext(extract('function safeRadarSignal(listing){', 'function _mtPass('), ctx);
  assert.equal(ctx.safeRadarSignal({지역: '중구', 시도: '인천', 시그널: ''}), 'HELD');
  assert.equal(ctx.safeRadarSignal({지역: '중구', 시도: '서울', 시그널: 'BUY'}), 'STRONG_BUY');
});

test('quicksale empty view names filter and source states separately', () => {
  const empty = {textContent: ''};
  const ctx = vm.createContext({
    document: {getElementById: () => empty},
    renderMtFilter() {}, inFocus: () => true, _mtPass: () => true, mapSplit() {},
    _mtBuyOnly: false,
    _qsMode: '급매', _qsList: [], _qsCertList: [], _qsData: {급매: {state: 'failed'}},
    _qsViewKey: () => 'test',
  });
  vm.runInContext(extract('function renderQuicksale(){', '// ===== 통합 매물('), ctx);
  ctx.renderQuicksale();
  assert.match(empty.textContent, /수집이 실패했습니다/);
  ctx._qsData.급매 = {state: 'empty'};
  ctx.renderQuicksale();
  assert.match(empty.textContent, /조회에 성공한 지역/);
  ctx._qsList = [{지역: '노원구', 급매갭: -2}];
  ctx.inFocus = () => false;
  ctx.renderQuicksale();
  assert.match(empty.textContent, /필터에서 제외됐습니다/);
});

test('listing evidence action requires exact area and escapes source attributes', () => {
  const ctx = vm.createContext({esc: s => String(s ?? '').replace(/[&<>"']/g,
    c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]))});
  vm.runInContext(extract('function qsEvidenceBtn(m){', '// ===== 통합 매물('), ctx);
  const button = ctx.qsEvidenceBtn({단지명:'A" onclick="alert(1)', 지역:'테스트구',
    총액:48000, ref:{전용면적:84.9,층:11}});
  assert.match(button, /data-name="A&quot; onclick=/);
  assert.doesNotMatch(button, /data-name="A" onclick=/);
  assert.match(button, /data-area="84.9"/);
  assert.match(button, /data-floor="11"/);
  assert.match(ctx.qsEvidenceBtn({단지명:'A', 지역:'테스트구', 호가:48000}), /전용면적·호가 확인 필요/);
});

test('radar cards and map ignore legacy cross-area discounts and show exclusive area', () => {
  let rendered;
  const ctx=vm.createContext({
    document:{getElementById:()=>({textContent:''})}, renderMtFilter(){},
    inFocus:()=>true, _mtPass:()=>true, _mtBuyOnly:false,
    _qsMode:'급매', _qsList:[{단지명:'비교단지',전용면적:59,평형:'84',호가:50000,급매갭:-37.5,중위시세:80000}],
    _qsCertList:[], _qsData:{급매:{state:'ready'}}, _qsViewKey:()=>'',
    mapSplit:(_list,_map,rows,options)=>{rendered={rows,options};},
    regionSignalBadge:grade=>`지역 신호 · ${grade==='HELD'?'판단 보류':grade}`,
    safeRadarSignal:()=> 'HELD', _mtMetric:(label,value)=>label+value,
    _eok:n=>(n/10000)+'억', txCostsSlot:()=>'', watchBtn:()=>'', reportBtn:()=>'',
    loanBtn:()=>'', cxDetailBtn:()=>'', cxSigBtn:()=>'', naverBtn:()=>'', esc:String,
  });
  vm.runInContext(extract('function qsAreaLabel(m){','// ===== 통합 매물('),ctx);
  ctx.renderQuicksale();
  assert.equal(rendered.rows.length,1);
  const row=rendered.rows[0], card=rendered.options.summary(row);
  const shown=JSON.stringify(card)+rendered.options.detail(row)+rendered.options.label(row);
  assert.match(card.right,/호가.*5억/);
  assert.match(card.sub,/전용 59㎡/);
  assert.match(card.nm,/지역 신호 · 판단 보류/);
  assert.match(shown,/공급사 급매 표시/);
  assert.doesNotMatch(shown,/-37\.5|8억|84평|중위시세/);
  assert.equal(rendered.options.color(row),rendered.options.color({...row,급매갭:0}));
  assert.equal(ctx.qsAreaLabel({평형:84}),'전용면적 확인 필요');
  assert.doesNotMatch(html,/id="qsGap"|시세 대비 저가 매물/);
});

function selectionHarness() {
  const classes = (...init) => {
    const s = new Set(init);
    return {contains: x => s.has(x), add: x => s.add(x), remove: x => s.delete(x)};
  };
  const det = {classList: classes('ms-detail'), style: {display: 'none'}, innerHTML: ''};
  const row = {classList: classes('ms-row'), nextElementSibling: det, setAttribute() {}, scrollIntoView() {}};
  const list = {querySelector: () => row, querySelectorAll: q => q === '.ms-detail' ? [det] : [row]};
  let release, popupOpens = 0;
  const state = {listId: 'list', items: [{}], coords: {}, markers: {}, sel: null,
    opt: {detail: () => '', geoq: () => 'synthetic'}, map: {setView() {}}};
  const ctx = vm.createContext({
    document: {getElementById: () => list}, _ms: {test: state},
    fetch: () => new Promise(r => {release = () => r({json: async () => ({coords: {synthetic: [37, 127]}})});}),
    plotPins() {state.markers[0] = {getElement: () => null, getLatLng: () => [37, 127],
      openPopup() {popupOpens++;}, closePopup() {}};},
  });
  vm.runInContext(extract('async function selectMsRow(', 'async function mapSplit('), ctx);
  vm.runInContext(extract('async function _focusPinOnly(', 'async function focusPin('), ctx);
  return {ctx, state, det, row, release: () => release(), opened: () => popupOpens};
}

test('second click closes and delayed geocode cannot restore selection', async () => {
  const h = selectionHarness();
  const first = h.ctx.selectMsRow('test', 0);
  assert.equal(h.det.style.display, 'block');
  await h.ctx.selectMsRow('test', 0);
  assert.equal(h.det.style.display, 'none');
  h.release();
  await first;
  assert.equal(h.state.sel, null);
  assert.equal(h.opened(), 0);
  assert.equal(Object.keys(h.state.coords).length, 0);
});

test('listing cards render before centroid lookup and stale pins are removed', async () => {
  let releaseCentroids;
  const events=[];
  const oldMarker={};
  const state={markers:{0:oldMarker},map:{removeLayer:layer=>events.push(layer===oldMarker?'remove-old':'remove-other')},
    _vpLocked:false};
  const ctx=vm.createContext({
    _ms:{map:state},initMap:()=>state,bindMapViewport(){},document:{getElementById:()=>null},
    renderMsList:(_map,indices)=>events.push(`render-${indices.length}`),
    plotPins:()=>events.push('pins'),applyViewportFilter:()=>events.push('viewport'),
    fetch:url=>url.startsWith('/api/region-centroids')
      ? new Promise(resolve=>{releaseCentroids=()=>resolve({json:async()=>({centroids:{서울:[37,127]}})});})
      : Promise.resolve({json:async()=>({coords:{}})}),
  });
  vm.runInContext(extract('function setListOnly(', '// 공용 지도 타일'),ctx);
  const pending=ctx.mapSplit('list','map',[{지역:'서울'}],{
    geoq:()=> '서울 테스트단지',regionOf:()=> '서울'});
  assert.equal(events[0],'remove-old');
  assert.equal(events[1],'render-1');
  assert.equal(typeof releaseCentroids,'function');
  assert.equal(events.includes('pins'),false);
  releaseCentroids();
  await pending;
  assert.deepEqual(events,['remove-old','render-1','pins','viewport']);
});

test('data reload invalidates in-flight map selection', async () => {
  const h = selectionHarness();
  const first = h.ctx.selectMsRow('test', 0);
  h.state._selectionGen++;
  h.release();
  await first;
  assert.equal(h.opened(), 0);
});

test('buyer candidate card distinguishes inquiry from infeasibility and expands in place', () => {
  const ctx = vm.createContext({esc: s => String(s ?? '').replace(/</g, '&lt;')});
  vm.runInContext(extract('function _buyerFour(', 'async function loadConclusion(){'), ctx);
  const eok = n => n == null ? '–' : `${n}만`;
  const auction = ctx._ccListingCard({유형: '경매', 단지명: '시험단지', 지역: '노원구',
    총액: 50000, 입찰상태: 'needs_review', 예산확인필요: true,
    decision: {feasibility: 'unknown', unknowns: ['권리 확인'], next_action: '권리 확인 후 검토'}}, eok);
  assert.match(auction, /<details class="cc-listing"/);
  assert.match(auction, /아직 입찰하지 않음/);
  assert.match(auction, /최저 입찰가입니다/);
  assert.match(auction, /돈/);
  assert.match(auction, /아직/);
  assert.match(auction, /권리 확인/);
  assert.match(auction, /다음/);
  assert.doesNotMatch(auction, /예산초과·참고|<div onclick="switchTab/);

  const estimated = ctx._ccListingCard({유형: '재건축', 단지명: '<가짜>', 지역: '노원구',
    추정가: 60000, 가격출처: '지역평단추정', 예산확인필요: true,
    decision: {feasibility: 'unknown', unknowns: ['현장 확인']}}, eok);
  assert.match(estimated, /가격과 돈을 확인해야 함/);
  assert.match(estimated, /지역 실거래 기반 참고가격/);
  assert.match(estimated, /이 지역 매물 호가 보기/);
  assert.match(estimated, /&lt;가짜>/);
  const lined = ctx._ccListingCard({유형:'급매', 단지명:'선', 지역:'노원구', 총액:10000,
    lines:{cash:'서버현금', price:'서버가격', unknown:'서버미확인', next:'서버다음'}}, eok);
  assert.match(lined, /서버현금/);
  assert.match(lined, /서버다음/);
  assert.doesNotMatch(lined, /매수 상한을 확정하면/);
});

test('listing price filter and budget sort require server-validated buyer fit', () => {
  const ctx = vm.createContext({
    _laPrice: {lo: 0, hi: 200000, min: 0, max: 150000},
  });
  vm.runInContext(extract('function _laAsk(x){', 'function renderAllListings(){'), ctx);
  assert.equal(ctx._laBudgetTier({총액: 40000,budget_fit:{status:'within'}}), 2);
  assert.equal(ctx._laBudgetTier({총액: null}), 1);
  assert.equal(ctx._laBudgetTier({총액: 80000,budget_fit:{status:'above'}}), 0);
  assert.equal(ctx._laBudgetTier({총액: 40000}), 1);
  assert.match(ctx._laBudgetLabel({총액: 40000,유형:'일반매물'}), /예산 비교 보류/);
  assert.equal(ctx._laPricePass({총액: null}), true);
  assert.equal(ctx._laPricePass({총액: 160000}), true);
  ctx._laPrice.active = true;
  assert.equal(ctx._laPricePass({총액: null}), false);
  assert.equal(ctx._laPricePass({총액: 10000}), true);
  assert.equal(ctx._laPricePass({총액: 160000}), false);
  assert.match(html, /내 예산 순/);
  assert.doesNotMatch(html, /언제·어디를 볼지/);
  assert.match(html, /지역 흐름 · 어느 지역을 살펴볼까요\?<\/b>\s*<span>가격·수급 추세와 판정 근거를 먼저 보고/);
  assert.match(html, /id="sigMap"/);
  assert.match(html, /onclick="switchTab\('signal'\)"[^>]*><svg aria-hidden="true"[^>]*>.*?<\/svg>지역 흐름</);
});

test('mixed listing kinds stay in separate groups before any ranking metric', () => {
  const ctx=vm.createContext({
    _SALE_TYPES:['일반매물','급매','찐매물'],
    _LA_TYPES:['매매','청약','경매','재건축'],
    _SIGRANK:{BUY:1,NEUTRAL:3},
    _laSort:'opp',
  });
  vm.runInContext(extract('function _laAsk(', 'function renderAllListings('),ctx);
  const rows=[
    {유형:'경매',총액:1000,기회도:99,시그널:'BUY'},
    {유형:'급매',총액:50000,기회도:5,시그널:'NEUTRAL'},
    {유형:'청약',총액:null,기회도:90,시그널:'BUY'},
    {유형:'일반매물',총액:60000,기회도:25,시그널:'BUY'},
  ];
  assert.deepEqual(rows.slice().sort(ctx._laCompareRows).map(x=>x.유형),
    ['일반매물','급매','청약','경매']);
  ctx._laSort='price_asc';
  assert.deepEqual(rows.slice().sort(ctx._laCompareRows).map(x=>x.유형),
    ['급매','일반매물','청약','경매']);
  assert.equal(ctx._laCategory(rows[1]),'매매');
  const notices=['완료','접수예정','발표대기','계약중','접수중'].map(지표값=>({유형:'청약',지표값}));
  assert.deepEqual(notices.sort(ctx._laCompareRows).map(r=>r.지표값),['접수중','접수예정','발표대기','계약중','완료']);
});

test('saved sale candidate gets a comparison priority only with fresh price and confirmed budget', () => {
  const ctx=vm.createContext({_watchCategory:()=> 'sale'});
  vm.runInContext(extract('function _watchRecommendationKey(', 'function renderListingWatch(){'),ctx);
  const ready={current:{price:50000,stale:false,source_conflict:false,
    budget_fit:{status:'within'},price_comparison:{상태:'관측비교',호가차이율:-6,표본수:4}}};
  assert.equal(ctx._watchComparisonReady(ready),true);
  for(const current of [
    {...ready.current,stale:true},
    {...ready.current,source_conflict:true},
    {...ready.current,budget_fit:{status:'unconfirmed_power'}},
    {...ready.current,price_comparison:{상태:'관측비교',호가차이율:-6,표본수:2}},
    {...ready.current,price_comparison:{상태:'보류',호가차이율:null,표본수:4}},
  ]) assert.equal(ctx._watchComparisonReady({current}),false);
  assert.equal(ctx._watchRecommendationKey(ready)[0],0);
  assert.equal(ctx._watchRecommendationKey({current:{...ready.current,stale:true}})[0],1);
  assert.doesNotMatch(ctx._watchRecommendationText({kind:'급매',current:{...ready.current,stale:true}}),/실거래 중앙값보다|확정 예산 안/);
});

test('report alternatives disclose unusable quote beside price', () => {
  const ctx=vm.createContext({esc:x=>String(x),_eok:x=>String(x)});
  vm.runInContext(extract('function _analysisDiscovery(', 'let _listingCompareGen='),ctx);
  const listing={key:'sale:a',name:'가상단지',kind:'일반매물',asking_manwon:50000,
    exclusive_m2:84,collected_at:'2026-10-17'};
  const render=extra=>ctx._analysisDiscovery({listing:{region:'노원구',name:'가상단지'},
    discovery:{alternatives:[{listing:{...listing,...extra},reason:'같은 단지'}]}});
  assert.match(render({stale:true}),/50000 · 지난 호가, 가격 비교 제외/);
  assert.match(render({source_conflict:true}),/50000 · 원천 충돌, 가격 비교 제외/);
  assert.doesNotMatch(render({}),/가격 비교 제외/);
});

test('comparison table labels an unusable quote as last observed, not current', () => {
  const ctx=vm.createContext({_eok:x=>String(x)});
  vm.runInContext(extract('function _listingCompareQuote(', 'async function listingCompareOpen('),ctx);
  const item={listing:{asking_manwon:50000}};
  assert.equal(ctx._listingCompareQuote(item),'50000');
  assert.match(ctx._listingCompareQuote({listing:{...item.listing,stale:true}}),/마지막 확인가 · 현재 호가 미확인/);
  assert.match(ctx._listingCompareQuote({listing:{...item.listing,source_conflict:true}}),/원천 충돌 · 현재 호가 미확인/);
  assert.equal(ctx._listingCompareQuote({listing:{asking_manwon:null}}),'호가 미확인');
});

test('budget quick range is exact, survives renewal and can be cleared without reapplying', () => {
  const elements={};
  const ctx=vm.createContext({document:{getElementById:id=>elements[id]??= {style:{},value:'',textContent:''}},
    _SALE_TYPES:['일반매물','급매','찐매물'],_laSel:new Set(['일반매물']),_laCurrentTypes:'일반매물',
    _laBudgetManwon:70000,_laPrice:null,_laPriceChoices:new Map(),
    _laData:[{유형:'일반매물',총액:50000}],renderAllListings:()=>{}});
  vm.runInContext(extract('function formatManwon(', 'const _eok ='),ctx);
  vm.runInContext(extract('function _laBudgetRange(', 'async function loadAllListings('),ctx);
  vm.runInContext(extract('function _laAsk(', 'function renderAllListings('),ctx);
  ctx.initLaPriceFilter();
  assert.equal(ctx._laPrice.min,63000); assert.equal(ctx._laPrice.max,77000);
  for(const [price,expected] of [[62999,false],[63000,true],[77000,true],[77001,false],[null,false]])
    assert.equal(ctx._laPricePass({유형:'일반매물',총액:price}),expected);
  assert.equal(ctx._laPricePass({유형:'청약',총액:null}),true,'sale defaults must not hide unpriced subscriptions');
  ctx._laBudgetManwon=200000; ctx.initLaPriceFilter();
  assert.equal(ctx._laPrice.max,220000);
  assert.equal(ctx._laPricePass({유형:'일반매물',총액:220001}),false,'upper endpoint is not infinity for the budget preset');
  ctx.resetLaPrice(); ctx.initLaPriceFilter();
  assert.equal(ctx._laPrice.active,false);
  ctx.resetLaBudget();
  elements.laPriceMin.value='43210'; elements.laPriceMax.value='76543'; ctx.onLaPrice();
  ctx._laData=[]; ctx.initLaPriceFilter();
  assert.equal(ctx._laPrice.min,43210); assert.equal(ctx._laPrice.max,76543);
  ctx._laCurrentTypes='급매'; ctx.initLaPriceFilter(); assert.equal(ctx._laPrice.mode,'budget');
  ctx._laCurrentTypes='일반매물'; ctx.initLaPriceFilter(); assert.equal(ctx._laPrice.min,43210);
  ctx._laBudgetManwon=null; ctx._laPriceChoices.clear(); ctx._laData=[{총액:50000}]; ctx.initLaPriceFilter();
  assert.equal(ctx._laPrice.active,false,'no invented budget for users without a confirmed amount');
});

test('home district uses verified geography and exclusive square metres, never pyeong or auction size', () => {
  const ctx=vm.createContext({_SALE_TYPES:['일반매물','급매','찐매물'],
    saleDistrict:{region:'중구',sido:'서울',code:'11140'},saleArea:59});
  vm.runInContext(extract('function matchesSaleDistrict(', 'function inFocus('),ctx);
  const offer={유형:'일반매물',지역:'중구',시도:'서울',지역코드:'11140',평형:59};
  for(const [size,expected] of [[54,true],['59.82',true],[64,true],[64.01,false],[53.99,false],[null,false],[84,false]])
    assert.equal(ctx.matchesDistrictSearch({...offer,ref:{전용면적:size}}),expected);
  for(const other of [{시도:'인천'}, {지역코드:'28110'}, {지역:'중'}, {지역식별상태:'held'},
                      {지역코드:null,시도:null}])
    assert.equal(ctx.matchesDistrictSearch({...offer,ref:{전용면적:59},...other}),false);
  assert.equal(ctx.matchesDistrictSearch({...offer,유형:'경매',ref:{건물면적:84}}),true);
  ctx.saleArea=84;
  assert.equal(ctx.matchesDistrictSearch({...offer,ref:{전용면적:84.92}}),true);
  assert.equal(ctx.matchesDistrictSearch({...offer,ref:{전용면적:59.92}}),false);
  ctx.saleArea=null;
  assert.equal(ctx.matchesDistrictSearch(offer),true);
});

test('sale navigation groups sources while supplier flags filter independently', () => {
  const ctx=vm.createContext({_SALE_TYPES:['일반매물','급매','찐매물'],
    document:{getElementById:()=>({value:''})},switchTab:()=>{}});
  vm.runInContext(extract('function openTypedList(', 'let _listingSub='),ctx);
  vm.runInContext(extract('function _laSalePass(', 'function _laAsk('),ctx);
  ctx.openTypedList('일반매물');
  assert.deepEqual([...ctx._laSel],['일반매물','급매','찐매물']);
  assert.equal(ctx._laSalePass({유형:'찐매물'}),true);
  ctx.openTypedList('급매');
  assert.equal(ctx._laSalePass({유형:'찐매물',supplier_flags:['urgent','certified']}),true);
  assert.equal(ctx._laSalePass({유형:'일반매물',supplier_flags:[]}),false);
  ctx.openTypedList('찐매물');
  assert.equal(ctx._laSalePass({유형:'일반매물',supplier_flags:['certified']}),true);
  assert.match(ctx._laSourceLabel({유형:'일반매물',source:'hanbang',supplier_flags:['certified']}),/한방.*공급사 인증 표시/);
  assert.match(html,/const _LA_TYPES=\['매매','청약','경매','재건축'\]/);
});

test('listing price line shows comparable conditions but never turns missing data into a discount', () => {
  const ctx=vm.createContext({});
  vm.runInContext(extract('function listingPriceLine(', 'function _laAsk('),ctx);
  const price={상태:'관측비교',호가차이율:-10,표본수:3,입력층:8};
  assert.match(ctx.listingPriceLine(price),/같은 전용면적·인근 층.*10% 낮음.*3건.*할인율 아님/);
  assert.match(ctx.listingPriceLine({...price,호가차이율:0}),/차이 없음/);
  assert.equal(ctx.listingPriceLine(price,true),'실거래 중앙값보다 10% 낮음');
  assert.match(ctx.listingPriceLine({...price,adjusted:{price:40000,count:6,gap_pct:3.7}}),/실거래 기반 추정가보다 3.7% 높음/);
  assert.match(ctx.listingPriceLine({...price,mixed_area:true},true),/유사 면적/);
  assert.match(ctx.listingPriceLine({...price,비교개월:9},true),/^9개월 참고/);
  assert.equal(ctx.listingPriceLine({...price,상태:'보류'},true),'');
  assert.equal(ctx.listingPriceLine({...price,상태:'보류'}),'');
  assert.equal(ctx.listingPriceLine({...price,호가차이율:null}),'');
  assert.equal(ctx.listingPriceLine(undefined),'');
  assert.match(signalV2,/listingPriceLine\(x\.listing\.price_comparison\)/);
});

test('current asking sample is labeled as a limited sample and held data is never narrated', () => {
  assert.match(html,/같은 공급사 호가 표본보다 낮은순/);
  assert.match(signalV2,/item\.asking_comparison/);
  assert.match(signalV2,/실거래 할인율이 아니며/);
});

test('trade-evidence sort puts supported lower quotes first and unverified rows last', () => {
  const ctx=vm.createContext({});
  vm.runInContext(extract('function _laTradePriceEvidence(', 'function renderAllListings(){'),ctx);
  const lower={기회도:10,price_comparison:{상태:'관측비교',호가차이율:-12,표본수:3}};
  const near={기회도:90,price_comparison:{상태:'관측비교',호가차이율:-2,표본수:8}};
  const equal={기회도:50,price_comparison:{상태:'관측비교',호가차이율:0,표본수:5}};
  const unknown={기회도:100,price_comparison:{상태:'보류',호가차이율:null,표본수:0}};
  assert.equal(ctx._laTradePriceEvidence({price_comparison:{...lower.price_comparison,비교개월:12}}),null);
  assert.ok(ctx._laCompareTradePrice(lower,near)<0);
  assert.ok(ctx._laCompareTradePrice(near,equal)<0);
  assert.ok(ctx._laCompareTradePrice(equal,unknown)<0);
  assert.ok(ctx._laCompareTradePrice(unknown,near)>0);
  assert.equal(ctx._laTradePriceEvidence({...lower,price_comparison:{상태:'관측비교',호가차이율:null,표본수:5}}),null);
  assert.equal(ctx._laTradePriceEvidence({...lower,price_comparison:{상태:'관측비교',호가차이율:-1,표본수:2}}),null);
  assert.match(html,/같은 면적 실거래보다 낮은순/);
  assert.match(html,/if\(_laSort==='trade_low'\) return _laCompareTradePrice\(a,b\)/);
  assert.match(html,/할인율 아님/);
  const askingLow={기회도:1,asking_comparison:{상태:'관측비교',호가차이율:-10,표본수:3}};
  const askingHigh={기회도:100,asking_comparison:{상태:'관측비교',호가차이율:2,표본수:4}};
  const askingUnknown={기회도:1000,asking_comparison:{상태:'보류',호가차이율:null,표본수:0}};
  assert.ok(ctx._laCompareAsking(askingLow,askingHigh)<0);
  assert.ok(ctx._laCompareAsking(askingHigh,askingUnknown)<0);
  assert.match(html,/if\(_laSort==='asking_low'\) return _laCompareAsking\(a,b\)/);
});

test('multiple observed price evidence is a discovery aid, not a blended deal score', () => {
  const ctx=vm.createContext({});
  vm.runInContext(extract('function _laTradePriceEvidence(', 'function renderAllListings(){'),ctx);
  const overlap={기회도:1,
    price_comparison:{상태:'관측비교',호가차이율:-5,표본수:4},
    asking_comparison:{상태:'관측비교',호가차이율:-8,표본수:3},
    price_reduction:{상태:'수집호가인하관측',차이율:-2,관측횟수:2,확인시각:100}};
  const one={기회도:99,price_comparison:{상태:'관측비교',호가차이율:-10,표본수:5}};
  const none={기회도:50,price_comparison:{상태:'관측비교',호가차이율:4,표본수:5}};
  assert.deepEqual(Array.from(ctx._laPriceEvidenceTypes(overlap)),['같은 면적 실거래','현재 수집 호가 표본','같은 매물 호가 인하']);
  assert.ok(ctx._laCompareEvidenceOverlap(overlap,one)<0);
  assert.ok(ctx._laCompareEvidenceOverlap(one,none)<0);
  assert.match(html,/여러 가격 근거 확인순/);
  assert.match(signalV2,/이 매물의 가격 적정성이나 매수 권고가 아닙니다/);
  assert.match(html,/if\(_laSort==='evidence_overlap'\) return _laCompareEvidenceOverlap\(a,b\)/);
});

test('observed source-price drops sort separately and are not rendered as transaction prices', () => {
  const ctx=vm.createContext({_eok:value=>`${value}만원`});
  vm.runInContext(extract('function _laTradePriceEvidence(', 'function renderAllListings(){'),ctx);
  const older={기회도:5,price_reduction:{상태:'수집호가인하관측',차이율:-3,관측횟수:2,확인시각:100}};
  const larger={기회도:90,price_reduction:{상태:'수집호가인하관측',차이율:-8,관측횟수:2,확인시각:90}};
  const newer={기회도:5,price_reduction:{상태:'수집호가인하관측',차이율:-3,관측횟수:2,확인시각:200}};
  const unknown={기회도:100,price_reduction:null};
  assert.ok(ctx._laComparePriceReduction(larger,older)<0);
  assert.ok(ctx._laComparePriceReduction(newer,older)<0);
  assert.ok(ctx._laComparePriceReduction(older,unknown)<0);
  assert.match(html,/수집 호가 인하 확인순/);
  assert.match(signalV2,/item\.price_reduction/);
  assert.match(signalV2,/실제 거래가·현재 판매 여부·인하 이유는 확인되지 않았습니다/);
});

test('merged watch button preserves existing aliases and removes only that listing on explicit toggle', async () => {
  const saved=new Set(['찐매물:123','급매:123','일반매물:999']),calls=[];
  const button={dataset:{watchKey:'급매:123',watchAliases:'["급매:123","찐매물:123"]'},setAttribute(){}};
  const ctx=vm.createContext({_watchKeys:saved,_watchPendingKeys:new Set(),esc:String,EVENTS:{LISTING_WATCH_ADD:'watch'},track(){},toast(){},
    document:{querySelectorAll:()=>[button],getElementById:()=>({style:{display:'none'}})},
    fetch:async(url,options)=>{calls.push([url,options.method]);return {ok:true};}});
  vm.runInContext(extract('function _watchAliases(', 'async function saveWatchPriceTarget('),ctx);
  assert.match(ctx.watchBtn('급매:123',['찐매물:123']),/aria-pressed="true"/);
  await ctx.toggleListingWatch(button);
  assert.equal(calls.length,2);
  assert.ok(calls.every(([url,method])=>method==='DELETE'&&decodeURIComponent(url).endsWith(':123')));
  assert.deepEqual([...saved],['일반매물:999']);
  assert.equal(button.textContent,'☆ 찜하기');
  await ctx.toggleListingWatch(button);
  assert.equal(calls[2][1],'POST');
  assert.equal(button.textContent,'★ 찜함');
});


test('weekly issue timestamps and article count agree with the expanded list', async () => {
  const now = Date.parse('2026-12-16T15:00:00Z');
  const items = Array.from({length:12}, (_,i)=>({topic:'재건축',title:'정비구역 '+i,
    pubdate:new Date(now-(i+1)*60000).toUTCString(),link:'https://example.org/'+i}));
  const wrap = {};
  const ctx = vm.createContext({Date:{now:()=>now,parse:Date.parse},document:{getElementById:()=>wrap},
    _dashCard:s=>s,_dashH:s=>s,_dashMore:(name,html)=>html,esc:String,
    fetch:async()=>({ok:true,json:async()=>({days:7,items})})});
  ctx.readDuringDeploy=ctx.fetch;
  vm.runInContext(extract('function _ago(pubdate)', '// ===== 매수력 확정서'),ctx);
  await ctx._loadIssues();
  assert.equal((wrap.innerHTML.match(/<a /g)||[]).length,12);
  assert.match(wrap.innerHTML,/12건/);
  assert.match(wrap.innerHTML,/정비사업/);
  assert.match(wrap.innerHTML,/12분 전/);
  assert.equal(ctx._ago(new Date(now+60000).toUTCString()),'');
});

const fundingMath = require('../src/realty_signal/web/presale-funding.js');
test('presale: won precision, contract-relative dates and unknown move-in',()=>{
  const {simulate,won,dueDate}=fundingMath;
  assert.equal(won('3097.7'),30977000);
  assert.equal(won('0.0001'),1);
  for(const v of ['','-1','1e3','0.00001','NaN','1,000'])assert.equal(won(v),null);
  assert.equal(dueDate('계약 후 30일 이내','2027-01-09'),'2027-02-08');
  assert.equal(dueDate('계약 후 30일 이내','2028-02-01'),'2028-03-02');
  const payments=[{won:44600000,date:'2027-01-09'},{won:401400000,date:'',pending:true}];
  const pending=simulate({price:446000000,cash:44600000,payments});
  assert.equal(pending.pending,true);
  assert.equal(pending.rows[1].gap,null);
  assert.equal(pending.total,446000000);
  payments[1].date='2027-02-08';
  assert.equal(simulate({price:446000000,cash:44600000,payments}).peak,401400000);
});
test('presale: later sale, loan or receipt never resolves an earlier cash shortfall',()=>{
  const {simulate}=fundingMath;
  const payments=[{won:100,date:'2027-01-01'},{won:300,date:'2027-02-01',loan:200},
    {won:100,date:'2027-03-01',self_pay:true},{won:500,date:'2027-04-01',loan:300}];
  const flows=[{kind:'cash',date:'2027-03-01',won:200},{kind:'sale',date:'2027-03-31',won:300},
    {kind:'cash',date:'2027-04-02',won:500},{kind:'expense',date:'2027-03-02',won:50}];
  const result=simulate({price:1000,cash:90,payments,flows});
  assert.deepEqual(result.rows.map(r=>r.gap),[10,310,210,260,760]);
  assert.deepEqual(result.rows.map(r=>r.scenario),[10,110,10,60,160]);
  assert.equal(result.rows[4].repay,200);
  assert.equal(result.first.date,'2027-01-01');
  assert.equal(result.total,1050);
  assert.equal(result.peak,760);
  assert.equal(result.projected,160);
  payments[2].loan=100;
  assert.throws(()=>simulate({price:1000,cash:90,payments,flows}),/대출/);
});
test('presale: no false success with malformed dates, negative cash or an unmatched payment total',()=>{
  const {simulate}=fundingMath;
  const base={price:1000,cash:500,payments:[{date:'2027-01-01',won:200},{date:'2027-02-02',won:800}]};
  for(const patch of [{price:1001},{cash:-1},{price:NaN},{cash:null},{flows:[{kind:'cash',date:'2027-01-02',won:-10}]}])
    assert.throws(()=>simulate({...base,...patch}));
  for(const patch of [{date:'2027-02-29'},{date:'2026-12-31'},{loan:1001},{date:''}])
    assert.throws(()=>simulate({...base,payments:[base.payments[0],{...base.payments[1],...patch}]}));
});
test('presale: pasted PDF row needs exact won sum and same-model maximum',()=>{
  const {parseRow}=fundingMath;
  assert.deepEqual(parseRow('446,000,000원\t44,600,000 401,400,000',44600),
    {price:446000000,values:[44600000,401400000]});
  for(const raw of ['446원000000 44600000 401400000','44,600 4,460 40,140','446,000,000 44,600,000 401,400,001',
      '446,000,000\n44,600,000 401,400,000','446,000,000 -44,600,000 401,400,000',
      '446,000,000 44,600,000 401,400,000만원','1,000,000,000 100,000,000 900,000,000'])
    assert.throws(()=>parseRow(raw,44600));
});

test('presale: relative months clamp to leap days and use actual second deposit',()=>{
  const {dueDate}=fundingMath;
  assert.equal(dueDate('계약 후 1개월','2028-01-31'),'2028-02-29');
  assert.equal(dueDate('계약 후 3개월','2027-11-30'),'2028-02-29');
  assert.equal(dueDate('2차 계약금 납부 후 2개월 이내','2026-12-19','','2026-12-31'),'2027-02-28');
  assert.equal(dueDate('2차 계약금 납부 후 2개월 이내','2026-12-19'),'2027-03-03');
  assert.equal(dueDate('입주일과 지정기간 종료일 중 이른 날','','2029-01-11'),'2029-01-11');
});

test('presale: stale selection cannot move the map and area hits are not parcel pins',async()=>{
  let resolveFirst,opened=0,view=null,closed=0,attempts=0;
  const note={isConnected:true,setAttribute(){}};
  const row={nextElementSibling:{querySelector:()=>note}};
  const st={_selectionGen:1,listId:'laList',items:[{ref:{관리번호:'77',공고번호:'11'}},{ref:{관리번호:'77',공고번호:'12'}}],
    opt:{notice:x=>x.ref},coords:{},markers:{},noticePoints:{},map:{setView:(p,z)=>{view=[p,z];},closePopup(){closed++;}}};
  const ctx=vm.createContext({_ms:{laMap:st},URLSearchParams,
    document:{getElementById:()=>({querySelector:()=>row,offsetWidth:620})},
    fetch:url=>url.endsWith('11')?new Promise(r=>resolveFirst=r):Promise.resolve({ok:true,json:async()=>++attempts===1?{status:'pending'}:({status:'ready',
      precision:'area',address:'테스트동',point:[37.3,127.1]})}),
    plotPins(){st.markers[1]={getElement:()=>null,getLatLng:()=>st.coords[1],openPopup(){opened++;},closePopup(){}};}});
  vm.runInContext(extract('async function _focusPinOnly(', 'async function focusPin('),ctx);
  const first=ctx._focusPinOnly('laMap',0,1);
  st._selectionGen=2;
  await ctx._focusPinOnly('laMap',1,2);
  resolveFirst({ok:true,json:async()=>({status:'ready',precision:'address',point:[37.5,127.2]})});
  await first;
  assert.equal(opened,1);
  assert.equal(attempts,2);
  assert.deepEqual(view,[[37.3,127.1],13]);
  assert.match(note.textContent,/지역 중심/);
  assert.equal(st.coords[0],undefined);
  ctx.fetch=async()=>({ok:true,json:async()=>({status:'unavailable'})});
  await ctx._focusPinOnly('laMap',0,2);
  assert.equal(closed,1);
  assert.match(note.textContent,/특정하지 못/);
});

test('thin trades give a range only and stay out of ordinary comparison and screening', () => {
  const ctx=reportFunctions();
  vm.runInContext(extract('function listingPriceLine(', 'function _laAsk(')+
    extract('function listingPriceCoverage(', 'function _laApplyResponse('),ctx);
  const p={상태:'보류',입력호가:50000,입력층:11,중앙값:null,호가차이율:null,
    sparse:{low:44000,high:56000,count:2,area_m2:59.97,first:'2026-04',last:'2026-10',index_date:'2026-12-14'}};
  assert.match(ctx.listingPriceLine(p),/추정 범위 4억 4,000만원~5억 6,000만원 · 거래 2건/);
  assert.match(ctx.listingPriceSummary(p,[],false),/범위 안에/);
  assert.match(ctx.listingPriceSummary({...p,입력호가:60000},[],false),/범위 위에/);
  assert.match(ctx.listingPriceSummary({...p,입력호가:43000},[],false),/범위 아래에/);
  assert.doesNotMatch(ctx.listingPriceSummary(p,[],true),/추정 범위|범위 안에/);
  assert.equal(ctx.listingPriceChart({asking_manwon:50000},p),'');
  assert.equal(ctx.listingSparse({...p,sparse:{...p.sparse,low:60000}}),null);
  assert.equal(ctx.adjustmentDetails(p,{source_conflict:true}),'');
  const rows=[{상태:'관측비교',adjusted:{}},{상태:'보류',adjusted:{}},p,{}]
    .map(price_comparison=>({source:'hanbang',유형:'일반매물',price_comparison}));
  assert.match(ctx.listingPriceCoverage([...rows,{source:'baroezip',유형:'급매'}]),
    /4건 중 3건\(75.00%\).*실거래 비교 1건 · 추정가만 1건 · 추정 범위만 1건 · 보류 1건/);
  assert.equal(ctx.listingPriceCoverage([]),'');
  const adjusted={price:49000,gap_pct:2,count:6,area_m2:59.97,index_price:47000,nearby_price:50000,
    nearby_count:3,nearby_first:'2026-04',nearby_last:'2026-10'};
  assert.match(ctx.adjustmentDetails({adjusted},{region:'구리시'}),/인근 층 실거래 3건[\s\S]*최종 추정가[\s\S]*⅔/);
});

test('long history shows size conversion, age, band width and separate registry counts', () => {
  const ctx=reportFunctions();
  vm.runInContext(extract('function listingPriceLine(', 'function _laAsk(')+
    extract('function listingPriceCoverage(', 'function _laApplyResponse('),ctx);
  const p={상태:'보류',입력호가:60000,입력층:8,history_months:24,registry:{asof:'2026-12-18'},
    sparse:{extended:true,similar:true,months:24,low:44000,high:62000,count:3,area_m2:59.97,
      min_m2:59.7,max_m2:59.97,width_pct:18,first:'2025-03',last:'2026-10',index_date:'2026-12-14'}};
  assert.match(ctx.listingPriceLine(p),/24개월 · 유사 면적 추정 범위/);
  assert.match(ctx.adjustmentDetails(p,{}),/59.7~59.97㎡[\s\S]*24개월[\s\S]*18%/);
  assert.match(ctx.listingPriceHeading(p),/유사 면적/);
  const row={source:'hanbang',유형:'일반매물',지역코드:'11350',price_comparison:p};
  assert.match(ctx.listingPriceCoverage([row,{...row,price_comparison:{registry:p.registry}}]),
    /2건 중 1건\(50.00%\).*24개월 조회 1개 지역.*1년 초과 이력 사용 1건.*대조 일치 2건/);
  const history={eligible:2,new_districts:4,pause:'daily_limit'};
  assert.match(ctx.listingPriceCoverage([row,row],history),
    /24개월 조회 1개 지역 · 1곳 추가 이력 대기 .*자동 수집 한도.*신설 4곳/);
  assert.doesNotMatch(ctx.listingPriceCoverage([row],{...history,eligible:1}),/대기|한도/);
  assert.doesNotMatch(ctx.listingPriceCoverage([row],{...history,pause:'sensitive'}),/sensitive|한도/);
});

test('address checks and different floor plans stay explicit on cards, coverage and reports', () => {
  const ctx=reportFunctions();
  vm.runInContext(extract('function listingPriceLine(', 'function _laAsk(')+
    extract('function listingPriceCoverage(', 'function _laApplyResponse('),ctx);
  const p={상태:'보류',입력호가:30000,입력층:10,sparse:{address_check:'different',extended:true,months:12,
    count:3,low:50000,high:72000,area_m2:59.98,min_m2:59.98,max_m2:59.98,index_date:'2026-12-14'}};
  assert.match(ctx.listingPriceLine(p,true),/주소 재확인/);
  assert.match(ctx.listingPriceHeading(p),/단지 후보/);
  assert.match(ctx.listingPriceSummary(p),/지번이 달라요/);
  assert.doesNotMatch(ctx.listingPriceSummary(p),/범위 아래|범위 위/);
  const row={source:'hanbang',유형:'일반매물',price_comparison:p};
  assert.match(ctx.listingPriceCoverage([row]),/1건 중 0건\(0.00%\).*보류 1건.*주소 재확인 1건/);
  const matched={상태:'관측비교',match_method:'project_history',호가차이율:-4,표본수:5};
  assert.match(ctx.listingPriceLine(matched,true),/^단지 이력 대조 · 실거래/);
  assert.match(ctx.listingPriceCoverage([row,{...row,price_comparison:matched},
    {...row,price_comparison:{sparse:{missing_parcel:true}}}]),
    /3건 중 1건\(33.33%\).*추정 범위만 0건 · 보류 2건.*이력 대조로 비교한 1건.*주소 재확인 1건 · 지번 미확인 1건/);
  p.sparse.prefix_differs=true;
  assert.match(ctx.listingPriceSummary(p),/앞부분이 달라요/);
  delete p.sparse.address_check;
  for(const [support,note] of [['upper',/7층/],['adjacent_size',/10%/],['pooled',/20%/],
      ['corroborated',/60%, 40%/],['near_floor',/3층/],['tower_check',/같은 동/],['floor_check',/위아래 5층/]]) {
    Object.assign(p.sparse,{support,anchor_month:'2026-05',anchor_m2:59.98,peer_min_m2:52,peer_max_m2:52,floor_distance:5,check_count:6});
    assert.match(ctx.adjustmentDetails(p,{}),note);
    assert.doesNotMatch(ctx.adjustmentDetails(p,{}),/undefined/);
  }
});

test('report separates complex trends and registered towers from layout asking samples', () => {
  const ctx=reportFunctions();
  vm.runInContext(signalV2.slice(signalV2.indexOf('function askingHistory('),
    signalV2.indexOf('function listingBudgetSummary(')),ctx);
  const price={상태:'보류',입력층:10,sparse:{area_m2:59.97,count:3,low:44000,high:61000,weighted:true,
    trend_pairs:3,trend_pp:-1.4,trend_months:24,same_tower_count:2,months:12,width_pct:16,index_date:'2026-12-14'}};
  const text=ctx.adjustmentDetails(price,{});
  assert.match(text,/같은 동으로 확인된 2건.*1.7배/);
  assert.match(text,/75%.*-1.4%p/);
  assert.doesNotMatch(text,/80%|서로 다른 달|거래의 중앙값/);
  assert.equal(ctx.adjustmentDetails(price,{stale:true}),'');
  const item={direction:'남동',supply_m2:82.12,rooms:3,asking_comparison:{상태:'관측비교',표본수:10,
    중앙값:51200,호가차이율:6,layout_peers:{표본수:4,중앙값:50000,호가차이율:-3}}};
  assert.match(ctx.listingSourcePriceFacts(item),/남동향.*방 3개.*82.12㎡[\s\S]*광고 4건[\s\S]*3% 낮아요/);
  assert.doesNotMatch(ctx.listingSourcePriceFacts({...item,source_conflict:true}),/남동향/);
  assert.doesNotMatch(ctx.listingSourcePriceFacts({...item,rooms:null}),/남동향/);
});

test('coverage gives one reason per withheld sale and excludes other providers',()=>{
  const ctx=reportFunctions();
  vm.runInContext(extract('function listingPriceCoverage(', 'function _laApplyResponse('),ctx);
  const row={source:'hanbang',유형:'일반매물',price_comparison:{hold_group:'identity'}};
  const text=ctx.listingPriceCoverage([row,row,{...row,stale:true},{...row,source:'baroezip'},
    {...row,price_comparison:{sparse:{},hold_group:'identity'}},{...row,price_comparison:{hold_group:'one_sale'}}]);
  assert.match(text,/5건 중 1건.*보류 4건.*보류 사유 단지 확인 2건 · 원천 확인 1건 · 거래 한 건뿐 1건/);
});
