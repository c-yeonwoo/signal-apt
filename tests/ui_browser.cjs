// Real Chromium DOM/keyboard/history tests with synthetic API data only.
// No production app lifespan, user DB, credentials, LLM or source calls.
const { chromium } = require('playwright');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const html = fs.readFileSync(path.join(__dirname, '../src/realty_signal/web/index.html'), 'utf8');
const journey = fs.readFileSync(path.join(__dirname, '../src/realty_signal/web/journey.css'), 'utf8');
const funding = fs.readFileSync(path.join(__dirname, '../src/realty_signal/web/presale-funding.js'), 'utf8');
const signalV2 = fs.readFileSync(path.join(__dirname, '../src/realty_signal/web/signal-v2.js'), 'utf8');

(async()=>{
  const browser = await chromium.launch({headless:true});
  try {
    await require('./ui_explore.cjs')(browser);
    const page = await browser.newPage({viewport:{width:360,height:800}});
    const homeInputs=[],errors=[], calls=[], quotePayloads=[], nickPayloads=[], eventPayloads=[], discoveryPayloads=[], explanationPayloads=[], targetPayloads=[], auctionScenarioPayloads=[];
    const watched=new Set(['급매:synthetic-1']);
    const watchTargets=new Map();
    const reportsByKey=new Map(), savedReports=new Map();
    let entranceChosen=false, tradeEnriched=false, regionReport=null, comparisonReport=null, occupancyChecked=false, commuteChecked=false;
    let generalRefreshCooldown=false, buildingUnavailable=false, costsVerified=false;
    let serverClientVersion='synthetic-v1';
    let regionReportFailures=0, seriesFailures=0, holdTrade=null;
    page.on('pageerror', e=>errors.push(e.message));
    await page.route('**/*', async route=>{
      const url=new URL(route.request().url());
      if(url.hostname!=='buyer.test') {
        if(url.pathname.includes('echarts')) return route.fulfill({contentType:'application/javascript',body:'window.echarts={init:()=>({resize(){},on(){},setOption(){},clear(){},getOption(){return {}}})};'});
        return route.fulfill({body:'',contentType:url.pathname.endsWith('.js')?'application/javascript':'text/css'});
      }
      if(url.pathname==='/') return route.fulfill({body:html.replace('__SIGNAL_APT_CLIENT_VERSION__','synthetic-v1'),contentType:'text/html'});
      if(url.pathname==='/assets/journey.css') return route.fulfill({body:journey,contentType:'text/css'});
      if(url.pathname==='/assets/presale-funding.js') return route.fulfill({body:funding,contentType:'application/javascript'});
      if(url.pathname==='/assets/signal-v2.js') return route.fulfill({body:signalV2,contentType:'application/javascript'});
      if(url.pathname==='/api/client-version') return route.fulfill({json:{client_version:serverClientVersion}});
      calls.push(url.pathname);
      let data={ready:false,items:[],listings:[],regions:[],actions:[],message:'합성 테스트 데이터'};
      if(url.pathname==='/api/auth/me') return route.fulfill({status:401,json:{}});
      if(url.pathname==='/api/notify-status') return route.fulfill({json:{blocked:[
        {channel:'telegram',available:true,linked:false,reason:'미연결'}]}});
      if(url.pathname==='/api/telegram/status') return route.fulfill({json:{available:true,linked:false}});
      if(url.pathname==='/api/alerts') return route.fulfill({json:{region_events:[],watch_events:[],
        timing:[],nbhd:[],changes:[],digest:[],unread:0,prefs:{}}});
      if(url.pathname==='/api/alerts/track-record') return route.fulfill({json:{ok:true,track_record:null}});
      if(url.pathname==='/api/alerts/seen') return route.fulfill({json:{ok:true}});
      if(url.pathname==='/api/auction/calc/auction-1') return route.fulfill({json:{terms_version:'case-v1',listing:{
        id:'auction-1','단지명':'검증단지','최저매각가':6400,'시세':12000,'인수보증금':null,
        '미납관리비':0,'수리비':0,'월임대료':0,'임대보증금':0},recommend:{},table:[]}});
      if(decodeURIComponent(url.pathname)==='/api/auction/calc/hank:1479397')
        return route.fulfill({json:{source:'hank',rights_ready:false,terms_version:'hank-v1',timing_note:'지난 기일입니다.',listing:{
          id:'hank:1479397','단지명':'목록단지','사건번호':'2026타경12',region:'수지구',
          '최저매각가':6400,'전용면적':0,'입찰기일':'2026-11-11'},recommend:{'입찰가':null},table:[]}});
      if(url.pathname==='/api/auction/scenario/auction-1'){
        const spec=route.request().postDataJSON(); auctionScenarioPayloads.push(spec);
        if(!spec.court_deposit || !spec.tax_rate) return route.fulfill({json:{status:'needs_review',
          missing:['법원 공고의 입찰보증금','개인 조건에 맞는 취득 관련 세율'],market_notes:['시세는 사용자 가정입니다.']}});
        return route.fulfill({json:{status:'assumption_only',purpose:spec.purpose,
          scenario_ceiling:7100,review_ceiling:null,market_notes:['시세는 사용자 가정입니다.'],
          missing:['동일 면적 국토부 실거래 3건 갱신'],
          scenario:{'입찰가':spec.bid,'목표충족':true,'자금충족':true,
            '경매총비용':7600,'최대필요현금':7600,'확인대출반영':0,
            '절약액':4500,'연간순현금흐름':300,'현금수익률':5.2}}});
      }
      if(decodeURIComponent(url.pathname)==='/api/auction/scenario/hank:1479397'){
        const spec=route.request().postDataJSON(); auctionScenarioPayloads.push(spec);
        if(!spec.exclusive_m2 || !spec.rights_reviewed || spec.assumed_inherited_cost==null)
          return route.fulfill({json:{status:'needs_review',missing:['전용면적 확인','권리·점유·인수보증금 확인'],market_notes:[]}});
        return route.fulfill({json:{status:'assumption_only',purpose:'owner',scenario_ceiling:7100,
          review_ceiling:null,missing:['인수금액은 사용자 가정'],market_notes:['시세는 사용자 가정입니다.'],
          scenario:{'입찰가':6400,'목표충족':true,'자금충족':true,'경매총비용':7000,
            '최대필요현금':7000,'확인대출반영':0,'절약액':4000}}});
      }
      if(url.pathname==='/api/events'){
        eventPayloads.push(route.request().postDataJSON());
        return route.fulfill({json:{ok:true}});
      }
      if(url.pathname==='/api/addr-search') return route.fulfill({json:{results:[
        {name:'중구청',address:'서울특별시 중구 다동',sigungu:'중구',sido:'서울',region_id:'kb:1114000000'},
        {name:'미확인 주소',address:'시군구 미확인',sigungu:'',sido:'',region_id:null}
      ]}});
      const decoded=decodeURIComponent(url.pathname);
      if(decoded==='/api/cycle'){
        const region=url.searchParams.get('region');
        const weekly=[-.045,-.02,.012,.035,.02,.04,.06,.08,.055,.043,.084,.096].map((change,i)=>({
          date:new Date(Date.UTC(2026,6,6+7*i)).toISOString().slice(0,10),change}));
        const market={span:12,phase:'회복기',candidate:'회복기',count:6,required:4,confirmed_on:'2026-09-07',
          confirmed_after:4,previous:-.096,recent:-.04};
        const early={span:8,phase:'상승기',candidate:'상승기',count:2,required:2,confirmed_on:'2026-09-21',
          confirmed_after:2,previous:-.025,recent:.06};
        const volume={activity:'활발',ratio:1.25,start:'202606',end:'202608',total:375,baseline_total:1200,
          checked_on:'2026-10-10',source:'서울부동산정보광장'};
        const rotation=(asof,held=false)=>(held?['수도권']:['서울','수도권']).map((scope,i)=>{
          const seoul=scope==='서울', rises=seoul?[-.43,.75,1.22,1.56,2]:[.46,2.18,2.03,.58,-.12];
          return {scope,asof,status:held?'historical':'ready',n_regions:seoul?25:82,
            start:'202606',end:'202608',gap:seoul?1.62:-1,local_tier:region==='테스트구'?'EB'[i]:null,
            tier_avgs:rises.map((avg_rise,k)=>({급지:'ABCDE'[k],avg_rise})),
            volume:{...volume,n_regions:seoul?25:74,ratio:seoul ? .615 : .803},
            warning:seoul?{level:3,label:'복합 경고',volume_low:true}:{level:0,label:'역전 없음',volume_low:false}};
        });
        if(region==='테스트구'){
          return route.fulfill({json:{region,region_id:'kb:1114000000',status:'ready',asof:'2026-09-28',rotation:rotation('2026-09-28'),
            phase:market.phase,market:{...market,candidate:'상승기',count:2},early,volume,price:{weekly}}});
        }
        return route.fulfill({json:region==='서울'?
          {region,status:'ready',phase:market.phase,market,early,volume,asof:'2026-09-21',rotation:rotation('2026-09-21'),
            phase_basis:{recent:-.04,previous:-.096,previous_count:26},price:{mom:.06,accel:.034,weekly},
            demand:{now:82,dir:'회복'}}:{region,status:'held',phase:null,asof:'2026-05-11',rotation:rotation('2026-05-11',true),
            observed_phase:'후퇴기',publication:{state:'waiting',checked_kst:'05.22 09:10'}}});
      }
      if(decoded==='/api/district-atlas'){
        const area=Number(url.searchParams.get('area')),price=area===59?50000:80000;
        const months=['202605','202606','202607','202608','202609','202610'];
        return route.fulfill({json:{sido:'11',area,months,rows:{
          'kb:1114000000':{count:25,median_manwon:price,computed_at:'2026-10-05T07:30:00+09:00',monthly:months.map((month,i)=>({
            month,count:[1,1,1,1,9,12][i],median_manwon:price}))},
          'kb:1111000000':{count:9,median_manwon:99990,monthly:[]},
        }}});
      }
      if(decoded.startsWith('/api/region-asks/')){
        const area=Number(url.searchParams.get('area'));
        return route.fulfill({json:{region_id:decoded.split('/').at(-1),area,status:'ready',items:[
          {name:'한단지',dong:'예시동',source:'hanbang',asking:area===59?32000:48000,
           exclusive_m2:area===59?58.59:84.63,floor:area===59?12:8,collected_at:'2026-10-01'}]}});
      }
      if(decoded.startsWith('/api/region-trade-prices/')){
        if(holdTrade)await holdTrade;
        const region=decoded.endsWith('1115000000')?'옆구':'테스트구';
        const area=Number(url.searchParams.get('area'));
        return route.fulfill({json:area===59
          ? {status:'insufficient_sample',region,area,region_id:decoded.split('/').at(-1),count:2,median_manwon:null,observed_months:['2026-08','2026-09'],computed_at:'2026-10-05'}
          : {status:'ready',region,area,region_id:decoded.split('/').at(-1),count:8,
            peer_cells:{'0:201:1':[5,region==='옆구'?62000:65000],'1:200:0':[5,region==='옆구'?53000:56000]},
            complexes:[{name:'테스트단지',dong:'예시동',count:4,median_manwon:50000}],median_manwon:region==='옆구'?70000:80000,
            observed_months:['2026-05','2026-10'],through_month:'2026-10',computed_at:'2026-10-05'}});
      }
      if(decoded==='/api/v2/regions/kb:1114000000/report' && regionReportFailures>0){
        regionReportFailures--;
        return route.fulfill({status:503,json:{detail:'synthetic source failure'}});
      }
      if(decoded==='/api/series/테스트구' && seriesFailures>0){
        seriesFailures--;
        return route.fulfill({status:503,json:{detail:'synthetic source failure'}});
      }
      if(['/api/v2/regions/테스트구/report','/api/v2/regions/kb:1114000000/report'].includes(decoded)) data={type:'region',report_id:'b'.repeat(64),
        subject:{region:'테스트구',region_id:'kb:1114000000'},asof:'2026-09-28',
        assessment:{display_grade:'매수',assessment_status:'ready',scope_note:'테스트 권역 자료',
          summary:'지역 신호만 보여 줍니다. 개별 매물의 가격 판단은 별도입니다.',raw_grade:'BUY',
          buy_rule:{passed:2,total:3,strong_buy_min:3,buy_min:2,expected_grade:'BUY'},
          reasons:[
            {reason_id:'jeonse_pressure',label:'전세수급 압력',value:180,threshold:170,unit:'지수',role:'driver',passing:true,inherited:true,source_region:'강북14개구'},
            {reason_id:'buyer_interest',label:'매수심리 관찰선',value:80,threshold:70,unit:'지수',role:'driver',passing:true,inherited:true,source_region:'강북14개구'},
            {reason_id:'sale_momentum',label:'최근 4주 주간 매매변동률 평균',value:0.01,threshold:0.03,unit:'%/주',role:'driver',passing:false,source_region:'테스트구'}],
          change:{type:'first_observation',changed_reasons:[]}},
        positive:[{reason_id:'jeonse_pressure',label:'전세수급 압력',value:180,previous_value:180,threshold:170,unit:'지수',role:'driver',passing:true}],
        cautions:[{reason_id:'sale_momentum',label:'매매 상승 관찰선 미충족',value:0.01,threshold:0.03,unit:'%/주',role:'driver',passing:false},
          {reason_id:'buyer_balance',label:'KB 응답 균형선 100 미만',value:80,previous_value:66,threshold:100,unit:'지수',role:'limitation',passing:false}],
        unknowns:[]};
      if(['/api/v2/regions/테스트구/report','/api/v2/regions/kb:1114000000/report'].includes(decoded)) regionReport=data;
      if(decoded==='/api/v2/regions/kb:1114000000/issued-history') data={status:'ready',records:[
        {grade:'매수',status:'ready',asof:'2026-09-28',issued_at:'2026-09-29T10:30+09:00',
          change:'source_revision',drivers:[{label:'전세수급 압력',passing:true},{label:'매매 흐름',passing:false}],
          cautions:['KB 응답 균형선 100 미만','<img src=x onerror=alert(1)>']},
        {grade:'관망',status:'ready',asof:'2026-09-28',issued_at:'2026-09-28T10:30+09:00',
          change:'first_record',drivers:[],cautions:[]}]};
      if(decoded==='/api/series/테스트구') data={metrics:{
        jeonse_supply:{dates:['2026-09-28'],values:[180],source_region:'강북14개구',label:'전세수급지수'},
        price_index:{dates:['2026-09-28'],values:[106],source_region:'테스트구',label:'매매가격지수'}
      },volume:null};
      if(url.pathname==='/api/complex-search') data={results:[
        {region:'테스트구',region_id:'kb:1114000000',name:'테스트단지',address:'서울 테스트구 <img src=x>'}]};
      if(decoded==='/api/buying-power/compare'){
        const body=route.request().postDataJSON();homeInputs.push(body);
        data={ready:true,rate:body.rate??0.042,rate_source:body.rate!=null?'manual':'example',years:30,
          homes:body.homes.map((h,i)=>({monthly:120+i*20,monthly_plus_one:138+i*25,
            monthly_limit:{budget:150,excess_won:0,plus_one_excess_won:i*130000},
            loan:20000,cash:h.price-20000,remaining:1000-i*2000,shortfall:i*1000,costs:{취득세:500}}))};
      }
      if(decoded==='/api/complex/테스트구/테스트단지/asking')data={status:'ready',items:[
        {exclusive_m2:59.9,area_group:59.9,asking:31000,source:'hanbang',collected_at:'2026-09-20'},
        {exclusive_m2:84.9,area_group:84.9,asking:48000,floor:11,source:'hanbang',collected_at:'2026-09-21'}]};
      if(decoded==='/api/complex/테스트구/테스트단지') data={단지명:'테스트단지',identity_status:'single_observed',prepared_at:'2026-12-16T11:05:03+09:00',through_month:'2026-12',
        평형별:[{평형:26,'전용㎡':84.9,reference_ready:true,최근매매:50000,평단가:2000,매매건수:4,
          비교거래:{상태:'관측',건수:4,중앙값:50000,최저:45000,최고:55000,거래월범위:'2026-08~2026-09'}}],
        매매추이:[{ym:'2026-08',평단가:2000,건수:4}],최근평단가:2000,총거래:4,기간:'2026-08',추세pct:0};
      if(decoded==='/api/complex/테스트구/테스트단지/building') data=buildingUnavailable
        ? {ok:false} : {ok:true,building:{세대수:123,건축년도:2005}};
      if(decoded==='/api/complex/테스트구/테스트단지/quote-check') {
        quotePayloads.push(route.request().postDataJSON());
        data={상태:'관측비교',입력호가:48000,입력층:11,
          중앙값:50000,표본수:4,호가차액:-2000,호가차이율:-4,거래월범위:'2026-08~2026-09'};
      }
      if(url.pathname==='/api/listing-costs') data={매수가:50000,'총매입가':51600,
        부대비용:{취득세:500,중개비:100,법무비:50,이사비:200,인테리어:750,합계:1600},
        가정:{주택수:0,규제지역:false},assumption_checks:{home_count_entered:costsVerified,policy_status:costsVerified?'verified':'unverified'},
        notes:['생애최초 취득세 감면(한도) 반영','규제 기준일 2026-07-01','가정 기반 추정 · 최종 비용 확인 필요']};
      if(url.pathname==='/api/action-plan') data={actions:[{key:'confirm_power',title:'예산 가정을 확인하세요',cta:'예산 설정',tab:'mypage'}]};
      if(url.pathname==='/api/complex-watch') data={ready:true,total:6,moved_total:1,quiet:false,
        items:[
          ...[1,2,3,4,5].map(i=>({key:`테스트구|조용한단지${i}`,'단지명':`조용한단지${i}`,'지역':'테스트구',changes:[]})),
          {key:'테스트구|호가단지','단지명':'호가단지','지역':'테스트구','평형':25,'거래가':48000,data_days:1,
            changes:[{kind:'new_trade','말':'새 실거래'}]}
        ],unavailable:[]};
      if(url.pathname==='/api/listings/all') data={listings:[],asof:'2026-09-21',meta:{private_access:false,data_age_days:7}};
      if(url.pathname==='/api/general-listings/refresh' && route.request().method()==='POST')
        return route.fulfill({json:generalRefreshCooldown?{ok:false,reason:'cooldown'}:{ok:true,count:1,regions:1}});
      if(url.pathname==='/api/weekly-issues') data={days:7,refresh_failed:true,
        blocked_reason:'뉴스 갱신이 지연돼 이전에 확인한 기사만 표시합니다.',
        items:[{title:'<b>이전 기사</b>',topic:'시장',link:'https://news.example/story'}]};
      if(url.pathname==='/api/freshness') {
        const now=Date.parse('2026-10-03T12:00:00Z')/1000;
        data={now,'기준일':'2026-09-21',kb_fetch:{observation_check:{asof:'2026-09-21',previous_asof:'2026-09-21',changed:false,checked_at:now-3600}},sources:[
          {key:'signal',label:'시장 시그널 (KB)',asof:'2026-09-21',ts:now-3600,cycle:'주 1회',note:'KB 자료'},
          {key:'auction',label:'경매 물건',ts:now-43201,max_age_seconds:43200,truncated:true},
          {key:'news',label:'부동산 뉴스',ts:null,last_refresh_ok:false,unavailable:true,max_age_seconds:3600},
          {key:'redev',label:'정비구역',ts:now-91*86400,max_age_seconds:90*86400},
          {key:'presale',label:'청약',ts:now-21601,last_refresh_ok:true,cycle:'조회 시 6시간 단위'},
          {key:'hanbang',label:'일반 아파트 매매',ts:now-120,last_refresh_ok:true,interrupted_region_count:1,
            attempts_7d:3,incomplete_7d:1,retry_at:now+600,last_attempt_at:now-30},
          {key:'trade',label:'국토부 실거래',ts:now-3600,prefetch_state:'delayed',cycle:'조회 시',note:'거래 자료'}]};
      }
      if(url.pathname==='/api/v2/discovery/regions') data={status:'ready',regions:[
        {code:'11140',region_id:'kb:1114000000',sido:'서울',name:'테스트구',label:'서울 · 테스트구'},
        {code:'11150',name:'조건없음',label:'서울 · 조건없음'},
        {code:'11160',name:'프로필없음',label:'서울 · 프로필없음'},
        {code:'11170',name:'중구',label:'서울 · 중구'},
        {code:'28125',name:'중구',label:'인천 · 중구'}]};
      if(url.pathname==='/api/v2/discovery') {
        const spec=route.request().postDataJSON()||{};
        discoveryPayloads.push(spec);
        const next=!!spec.cursor, finance=!!spec.max_monthly_manwon;
        const noMatch=spec.region_code==='11150';
        const noProfile=finance&&spec.prefer_region_code==='11160';
        const preferred=!!spec.prefer_max_price_manwon||!!spec.prefer_min_area_m2;
        const candidate={listing:{key:next?'일반매물:synthetic-2':'일반매물:synthetic-1',
          name:next?'두번째 후보':'첫번째 후보',region:'테스트구',kind:'일반매물',asking_manwon:50000,
          exclusive_m2:59,rooms:3},
          eligibility:finance?'verify':'matched',recommendation_reason:'호가 조건 부합',
          tradeoff:'자료 확인',verify_next:'판매 여부 확인',
          preference:preferred?{region:'테스트구',matched:true,score:spec.priority==='price'?75:67,coverage:spec.priority==='price'?75:67,
            priority:spec.priority||'balanced',
            satisfied:2,known:2,total:3,details:[
              {field:'region',label:'선호 지역',status:'matched'},
              {field:'price',label:'선호 호가',status:'matched'},
              {field:'area',label:'선호 면적',status:'unknown'}]}:
            {region:'테스트구',matched:true,coverage:100},
          finance:finance?noProfile?{status:'no_confirmed_profile',reason:'매수력 확정 필요'}:
            {status:'policy_unverified',monthly_manwon:120,cash_manwon:20000,
              reason:'대출 규제·세율 최신성 미검증'}:null};
        const exceededCandidate={...candidate,listing:{...candidate.listing,key:'일반매물:synthetic-exceeded',
          name:'조건초과 후보',asking_manwon:70000},eligibility:'exceeded',
          tradeoff:noMatch?'선택한 필수 지역 밖의 매물입니다.':'호가가 설정한 상한보다 높습니다.'};
        data={private_access:true,source_state:'partial',coverage:{regions:['테스트구']},
          sources:[{kind:'일반매물',state:'partial'},{kind:'급매',state:'failed'}],
          counts:finance?{matched:0,verify:1,explore:0,exceeded:1}:{matched:noMatch?0:2,verify:0,explore:0,exceeded:1},
          single_condition_relaxations:noMatch?{region_code:1}:{},
          next_cursor:finance||next?null:'synthetic-next',
          finance_context:finance?{status:noProfile?'no_confirmed_profile':'ready',policy_status:'unverified'}:null,
          groups:{matched:finance||noMatch?[]:[candidate],verify:finance?[candidate]:[],explore:[],
            exceeded:spec.include_exceeded?[exceededCandidate]:[]}};
        if(spec.move_in_by){
          const occupancyPass=occupancyChecked && spec.move_in_by>='2026-12-08';
          const occupancyFail=occupancyChecked && !occupancyPass;
          candidate.constraints=[{field:'move_in_by',status:occupancyPass?'pass':occupancyFail?'fail':'unknown'}];
          candidate.listing.move_in=occupancyChecked?{status:'dated',date:'2026-12-08'}:null;
          candidate.eligibility=occupancyPass?'matched':occupancyFail?'exceeded':'verify';
          data.counts={matched:occupancyPass?1:0,verify:occupancyChecked?0:1,explore:0,exceeded:occupancyFail?1:0};
          data.groups={matched:occupancyPass?[candidate]:[],verify:occupancyChecked?[]:[candidate],explore:[],exceeded:spec.include_exceeded&&occupancyFail?[candidate]:[]};
          data.next_cursor=null;
        }
        if(spec.max_commute_minutes){
          const commutePass=commuteChecked&&spec.max_commute_minutes>=54;
          const commuteFail=commuteChecked&&!commutePass;
          candidate.listing.coordinate=[37.65,127.06];
          candidate.listing.commute=commuteChecked?{status:'observed',minutes:54}:null;
          candidate.verify_next='저장된 직장까지의 대중교통 경로를 확인하세요.';
          candidate.constraints=[{field:'max_commute_minutes',status:commutePass?'pass':commuteFail?'fail':'unknown'}];
          candidate.eligibility=commutePass?'matched':commuteFail?'exceeded':'verify';
          data.commute_context={status:spec.prefer_region_code==='11160'?'missing_work':'ready'};
          data.counts={matched:commutePass?1:0,verify:commuteChecked?0:1,explore:0,exceeded:commuteFail?1:0};
          data.groups={matched:commutePass?[candidate]:[],verify:commuteChecked?[]:[candidate],explore:[],
            exceeded:spec.include_exceeded&&commuteFail?[candidate]:[]};
          data.next_cursor=null;
        }
        if(spec.max_price_manwon===61000){
          const stale={...candidate,listing:{...candidate.listing,key:'일반매물:synthetic-stale',
            name:'지난 호가 후보',asking_manwon:120000,stale:true},eligibility:'verify',
            recommendation_reason:'지난 수집 호가는 설정한 상한보다 높았습니다. 현재 가격은 확인되지 않아 예산 적합성을 보류했습니다.',
            tradeoff:'지난 호가 기준으로는 예산을 넘었습니다.',verify_next:'최신 호가를 확인하세요.'};
          data.counts={matched:0,verify:1,explore:0,exceeded:0};
          data.groups={matched:[],verify:[stale],explore:[],exceeded:[]};
          data.next_cursor=null;
        }
        if(spec.max_price_manwon===62000){
          const conflict={...candidate,listing:{...candidate.listing,key:'찐매물:synthetic-conflict',
            name:'원천 충돌 후보',asking_manwon:120000,source_conflict:true},eligibility:'verify',
            recommendation_reason:'같은 원천 ID의 매물 정보가 서로 달라 조건 판정을 보류했습니다.',
            tradeoff:'현재 알려진 조건에서는 양보할 점을 확인하지 못했습니다.',
            verify_next:'원천에서 단지·전용면적·층, 판매 여부와 실제 호가를 먼저 확인하세요.'};
          data.counts={matched:0,verify:1,explore:0,exceeded:0};
          data.groups={matched:[],verify:[conflict],explore:[],exceeded:[]};
          data.next_cursor=null;
        }
      }
      if(url.pathname==='/api/v2/discovery/occupancy') {
        occupancyChecked=true;
        data={status:'dated',date:'2026-12-08',source:'hanbang_detail'};
      }
      if(url.pathname==='/api/v2/discovery/commute') {
        commuteChecked=true;
        data={status:'observed',minutes:54,source:'Kakao 대중교통 경로'};
      }
      if(url.pathname==='/api/v2/listings/report' && url.searchParams.get('key')==='일반매물:forbidden')
        return route.fulfill({status:403,json:{detail:'forbidden'}});
      const naverMatched=url.pathname==='/api/v2/listings/report' && ['급매:naver-match',
        '일반매물:stale-report','일반매물:conflict-report','일반매물:thin-report','일반매물:above-report'].includes(url.searchParams.get('key'));
      const auctionReport=url.pathname==='/api/v2/listings/report' && url.searchParams.get('key')==='경매:auction-1';
      if(url.pathname==='/api/v2/listings/report') data={type:'listing',report_id:'synthetic-report',
        subject:{key:url.searchParams.get('key'),name:'한방테스트단지',region:'테스트구',
          kind:auctionReport?'경매':'일반매물',region_code:'11140',asking_manwon:auctionReport?42000:50000,exclusive_m2:59,region_identity_status:'matched',collected_at:'2026-09-29',
          coordinate:url.searchParams.get('key')==='일반매물:location-auto'?[37.65,127.07]:null,
          naver_complex_no:naverMatched?'12345':null,
          asking_comparison:naverMatched?{상태:'관측비교',표본수:4,중앙값:53000,호가차이율:-5.7}:null,
          asking_history:naverMatched?[
            {observed_at:'2026-09-29T16:00:00+09:00',asking_manwon:50000},
            {observed_at:'2026-09-29T09:00:00+09:00',asking_manwon:51000},
            {observed_at:'2026-09-23T10:00:00+09:00',asking_manwon:49000}]:[],
          price_reduction:naverMatched?{상태:'수집호가인하관측',차이율:-2}:null},
        price:naverMatched?{'상태':'관측비교','표본수':6,'입력층':8,'가격대':{하단:51000,상단:54000,준공연도:2001,거래월수:2},'호가차이율':-3.8,'비교기준일':'2026-09-29',
          '중앙값':52000,'범위':[49000,55000],'거래월범위':'2026-07~2026-09',
          '비교기준':'같은 단지·전용면적·입력 층 ±2층'}:
          {'상태':'관측비교','표본수':3},
        complex:{identity_status:'single_observed','시그널':'BUY',
          '단지시그널':{'등급':'HELD','판정상태':'held','주의':'지역 판정 보류'}},
        finance:naverMatched?{cash:26000,monthly:138,monthly_plus_one:157,monthly_limit:{budget:150,excess_won:0,plus_one_excess_won:70000},rate:.0437,years:30,policy:'unverified'}:null,
        buyer_fit:naverMatched?{status:'within',gap_manwon:3000}:{status:'unknown'},
        positive:[{text:'동일 조건 실거래가 있습니다.'}],
        cautions:[{text:'현재 판매 여부는 확인되지 않았습니다.'}],
        next_actions:[auctionReport?'중개사에게 실제 호가 확인':'실제 호가 확인'],evidence:[{id:'trades',label:'국토부 실거래',asof:'2026-09-29',status:'관측'}]};
      if(url.pathname==='/api/v2/listings/report' && url.searchParams.get('key')==='일반매물:profile-fail')
        data.partial_failures=['buyer_profile_unavailable'];
      if(url.pathname==='/api/v2/listings/report' && url.searchParams.get('key')==='일반매물:cost-held'){
        data.subject.source_conflict=true;
        data.price={상태:'보류',이유:'원천 정보 충돌'};
      }
      if(url.pathname==='/api/v2/listings/report' && url.searchParams.get('key')==='일반매물:ambiguous-cache'){
        data.partial_failures=['trade_cache_unavailable'];
        data.price={상태:'보류',이유:'같은 이름에 여러 단지나 주소가 있어 거래를 합치지 않았습니다.',evidence_status:'ambiguous'};
      }
      if(url.pathname==='/api/v2/listings/report' && url.searchParams.get('key')==='일반매물:trade-missing' && !tradeEnriched)
        data.partial_failures=['trade_cache_unavailable'];
      if(url.pathname==='/api/v2/listings/report') {
        const key=url.searchParams.get('key');
        if(key==='일반매물:sparse'){
          data.subject.floor=4;
          data.price={상태:'보류',입력층:4,입력호가:50000,중앙값:null,호가차이율:null,
            sparse:{low:44000,high:56000,count:2,first:'2026-05',last:'2026-09',
              area_m2:59.97,missing_parcel:true,index_date:'2026-09-28'}};
        }
        if(key==='일반매물:adjusted'){
          data.subject.floor=4;
          data.price={상태:'보류',입력층:4,중앙값:null,호가차이율:null,
            adjusted:{price:55000,gap_pct:-9.1,count:5,first:'2026-05',last:'2026-09',
              area_m2:59,raw_median:54000,floor_median:53800,index_date:'2026-09-28'}};
        }
        if(key==='일반매물:floor-12'||key==='일반매물:same-12'){
          data.subject.floor=12;
          data.buyer_fit={status:'unknown',reason_code:'region_mismatch'};
          data.price=key==='일반매물:floor-12'?
            {상태:'보류',입력호가:50000,입력층:12,adjusted:{price:55000,gap_pct:-9.1,count:5,
              first:'2026-05',last:'2026-09',area_m2:59,raw_median:54000,floor_median:53800,index_date:'2026-09-28'}}:
            {상태:'보류',이유:'같은 이름의 단지 구분 필요'};
          data.subject.ad_token=key==='일반매물:floor-12'?'token-A':'token-B';
          data.subject.ad_label=key==='일반매물:floor-12'?'광고 1 · 26.12.17 등록':'광고 2 · 26.11.13 등록';
        }
        if(key==='일반매물:issued-report'){
          data.subject.region_signal={grade:'BUY',previous:true,region_id:'kb:1114000000',asof:'2026-09-28'};
          data.complex.시그널='HELD';
          data.complex.단지시그널={판정상태:'held',등급:'HELD',근거부족:['지역 안전 판정']};
        }
        if(key==='일반매물:stale-report') data.subject.stale=true;
        if(key==='일반매물:conflict-report') data.subject.source_conflict=true;
        if(key==='일반매물:thin-report') data.price.표본수=2;
        if(key==='일반매물:above-report') data.buyer_fit={status:'above',gap_manwon:-2000};
      }
      if(url.pathname==='/api/v2/listings/report') reportsByKey.set(url.searchParams.get('key'),data);
      if(/^\/api\/v2\/reports\/[^/]+\/explanations$/.test(url.pathname)) {
        const payload=route.request().postDataJSON(); explanationPayloads.push(payload);
        const region=payload.type==='region';
        const fallback=region&&payload.mode==='counterevidence';
        return route.fulfill({status:200,json:{job_id:'test-job',status:fallback?'failed':'succeeded',result:{
          report_id:decodeURIComponent(url.pathname.split('/')[4]),mode:payload.mode,
          source:fallback?'deterministic_fallback':'model_validated',
          summary:fallback?'현재 판정에 반대되는 근거와 한계를 먼저 확인하세요.':'현재 리포트의 가격 근거를 확인하세요.',
          claims:fallback?[]:[region?{text:'전세수급 자료와 반대 근거를 함께 확인해야 합니다.',evidence_ids:['jeonse_pressure']}:
            {text:'거래 표본의 한계를 먼저 확인해야 합니다.',evidence_ids:['trades']}],
          cautions:['현재 판매 여부는 별도 확인이 필요합니다.'],limit:'현장 확인 전에는 결론을 보류하세요.'}}});
      }
      if(url.pathname==='/api/v2/comparisons') {
        const keys=route.request().postDataJSON().keys;
        data={type:'comparison',report_id:'c'.repeat(64),basis:'같은 조건 가격 비교',items:keys.map((key,i)=>({
          listing:{key,kind:'일반매물',name:i?'두번째테스트단지':'한방테스트단지',region:'테스트구',
            asking_manwon:i?47000:50000,exclusive_m2:84.5,collected_at:'2026-09-29'},
          price:{상태:'관측비교',표본수:3,호가차이율:i?-4:2}})),cautions:[],unknowns:['수리 상태']};
        comparisonReport=data;
      }
      if(url.pathname==='/api/v2/listings/report-enrich') {
        tradeEnriched=true;
        data={ok:true};
      }
      if(url.pathname==='/api/v2/report-snapshots' && route.request().method()==='POST') {
        const request=route.request().postDataJSON(), report=request.type==='region'?regionReport:
          request.type==='comparison'?comparisonReport:reportsByKey.get(request.key);
        if(!report || request.report_id!==report.report_id) return route.fulfill({status:409,json:{}});
        savedReports.set(request.report_id,{report:structuredClone(report),saved_at:1780000000});
        return route.fulfill({status:201,json:{report_id:request.report_id,saved_at:1780000000}});
      }
      if(url.pathname==='/api/v2/report-snapshots') data={items:[...savedReports.values()]
        .filter(saved=>!url.searchParams.get('key')||(saved.report.subject?.key||saved.report.subject?.region_id)===url.searchParams.get('key'))
        .map(saved=>({report_id:saved.report.report_id,subject_key:saved.report.subject?.key||saved.report.subject?.region_id,
          kind:saved.report.type==='comparison'?'비교:개인':saved.report.subject?.kind||'지역',
          name:saved.report.type==='comparison'?'2개 매물 비교':saved.report.subject?.name||saved.report.subject?.region,asof:saved.report.asof,
          saved_at:saved.saved_at}))};
      if(url.pathname.startsWith('/api/v2/report-snapshots/')) {
        const id=decodeURIComponent(url.pathname.split('/').at(-1));
        if(route.request().method()==='DELETE') {
          const deleted=savedReports.delete(id);
          return route.fulfill(deleted?{json:{deleted:true}}:{status:404,json:{}});
        }
        const saved=savedReports.get(id);
        return route.fulfill(saved?{json:saved}:{status:404,json:{}});
      }
      if(url.pathname==='/api/general-listings') data={ready:true,state:'partial',regions:['테스트구'],last_success_at:1780000000,
        refresh:{limited_regions:['테스트구'],failed_requests:0},listings:[{hanbang_id:'synthetic-hb-1',단지명:'한방테스트단지',지역:'테스트구',호가:50000,전용면적:84.5,층:12,등록일:'2026-09-29'}]};
      if(url.pathname==='/api/listing-analysis'){
        const second=url.searchParams.get('key')==='일반매물:synthetic-hb-2';
        const listing={key:second?'일반매물:synthetic-hb-2':'일반매물:synthetic-hb-1',kind:'일반매물',
          name:second?'두번째테스트단지':'한방테스트단지',region:'테스트구',
          asking_manwon:second?47000:50000,exclusive_m2:84.5,floor:12,source:'hanbang',collected_at:'2026-09-29',coordinate:[37.65,127.07]};
        const buyer_fit={status:second?'within':'above',gap_manwon:second?1000:-2000,
          note:'호가와 확정 매수력만 비교합니다. 취득세·대출 승인·수리비는 별도 확인해야 합니다.'};
        data=url.searchParams.get('stage')==='base'?{status:'base',listing,buyer_fit}:{status:'ready',listing,buyer_fit,
          price:{상태:'관측비교',중앙값:49000,표본수:3,호가차이율:2,비교기준일:'2026-09-29',비교기준:'동일 단지·면적'},
          trades:[{month:'2026-09',price_manwon:48000,floor:10},{month:'2026-09',price_manwon:49000,floor:12},
            {month:'2026-09',price_manwon:50000,floor:13}],complex:{총거래:3},building:{},
          pros:[],cautions:[{text:'호가는 비교거래보다 높습니다.',evidence:'trades'}],
          mobility:{reason:'출입구 미확인'},school:{reason:'통학구역 미확인'},
          amenities:{reason:'시설 미확인'},development:{reason:'사업자료 미확인'},
          questions:['현재 판매 가능 여부는?'],evidence:[{label:'국토부 실거래',asof:'2026-09-29',status:'관측'}]};
      }
      if(url.pathname==='/api/listing-compare'){
        const keys=route.request().postDataJSON().keys;
        data={items:keys.map((key,i)=>({listing:{key,kind:'일반매물',name:i?'두번째테스트단지':'한방테스트단지',
          region:'테스트구',asking_manwon:i?47000:50000,exclusive_m2:84.5,floor:12,collected_at:'2026-09-29'},
          asking_per_m2_manwon:i?556.2:591.7,budget_fit:'unknown',building:{},
          price:{상태:'관측비교',호가차이율:i?-4:2,표본수:3,중앙값:49000,비교기준일:'2026-09-29'}})),
          warnings:['확정 매수력이 없습니다.'],basis:'같은 면적 국토부 실거래',not_compared:['수리 상태']};
      }
      if(url.pathname==='/api/listing-discovery') data={
        alternatives:[{listing:{key:'일반매물:synthetic-hb-2',kind:'일반매물',name:'두번째테스트단지',
          asking_manwon:47000,exclusive_m2:84.5,collected_at:'2026-09-29'},reason:'같은 지역·비슷한 전용면적·호가대'}],
        headlines:[{title:'테스트구 주택 소식',url:'https://news.example/story',published_at:'2026-09-28',
          match:'지역명 문자열 일치(단지 관련 미확인)'}],
        source_note:'현재 수집분 기준',news_note:'사업 단계 미확인'};
      if(url.pathname==='/api/listing-discovery/commute') data={status:'partial',
        selected:{key:'일반매물:synthetic-hb-1',status:'observed',minutes:39},
        alternatives:[{key:'일반매물:synthetic-hb-2',status:'observed',minutes:31}],
        note:'실제 출퇴근 시간대를 보증하지 않습니다.'};
      if(url.pathname==='/api/listing-kapt') data={status:'observed',source:'K-APT',
        source_url:'https://www.data.go.kr/data/15058453/openapi.do',name:'한방테스트단지',
        households:220,builder:'시험건설',parking_spaces:150,parking_per_household:0.68,
        retrieved_at:'2026-09-29',address:'테스트구 합성 주소',note:'주차 가능 여부를 뜻하지 않습니다.'};
      if(url.pathname==='/api/listing-entrance'){
        entranceChosen=route.request().method()==='PUT';
        data={ok:true};
      }
      if(url.pathname==='/api/listing-location' && url.searchParams.get('key')==='일반매물:location-fail')
        return route.fulfill({status:503,json:{}});
      if(url.pathname==='/api/listing-location' && url.searchParams.get('key')==='일반매물:location-slow')
        await new Promise(r=>setTimeout(r,180));
      if(url.pathname==='/api/listing-location') data={
        listing:{name:'한방테스트단지'},
        school:{status:'candidate',reason:'매물 표시 좌표 기준 후보',boundary_near:false,zones:[
          {name:'테스트 통학구역',schools:[{name:'테스트초'}]}]},
        mobility:{status:'partial',origin_source:entranceChosen?'user_marked_candidate':'listing_point',
          reason:entranceChosen?'내가 지도에서 지정한 출입구 후보 기준입니다.':'출입구 미확인',
          station_walk:{status:'observed',destination:'테스트역',minutes:8,distance_m:620,path:[]}},
        amenities:{status:'partial',by_category:{SW8:{label:'지하철역',places:[{name:'테스트역',distance_m:550}]}}},
        evidence:[{label:'학구도안내서비스',status:'표시 좌표 기준 후보',asof:'2026-03-20'}]};
      if(url.pathname==='/api/advisor/stream'){
        nickPayloads.push(route.request().postDataJSON());
        return route.fulfill({contentType:'text/event-stream',body:'data: {"type":"delta","text":"선택 매물의 가격을 확인하세요."}\n\ndata: {"type":"done","used":["get_selected_listing_report"]}\n\n'});
      }
      if(url.pathname==='/api/listing-watch') {
        if(route.request().method()==='POST') {
          watched.add(route.request().postDataJSON().key);
          return route.fulfill({json:{ok:true}});
        }
        if(route.request().method()==='DELETE') {
          watched.delete(url.searchParams.get('key'));
          return route.fulfill({json:{ok:true}});
        }
        data={items:[...watched].map(key=>({key,kind:key.split(':')[0],name:'테스트단지',region:'테스트구',saved_price:60000,
          target_price:watchTargets.get(key)??null,
          price_change:-10000,current:{key,kind:key.split(':')[0],name:'테스트단지',region:'테스트구',price:50000},
          alternatives:key==='급매:synthetic-1'?[{key:'급매:synthetic-2',kind:'급매',name:'테스트단지',region:'테스트구',price:52000,reason:'같은 단지의 다른 매물'}]:[]}))};
      }
      if(url.pathname==='/api/listing-watch/price-target') {
        if(route.request().method()==='PUT') {
          const payload=route.request().postDataJSON();
          targetPayloads.push(payload);
          watchTargets.set(payload.key,payload.target_manwon);
          return route.fulfill({json:{ok:true,target_manwon:payload.target_manwon}});
        }
        watchTargets.delete(url.searchParams.get('key'));
        return route.fulfill({json:{ok:true}});
      }
      if(url.pathname==='/api/asks') data={ready:true,budget:61000,asks:[
        {'단지명':'호가단지','지역':'테스트구','유형':'급매','총액':48000,
          lines:{cash:'필요현금',price:'원천 호가',unknown:'은행 심사',next:'호가 확인'}}]};
      if(url.pathname==='/api/shortlist') data={ready:true,budget:60000,pyeong:25,candidates:[
        {'단지':'테스트 단지 A',region:'테스트구','예상가':50000,'자금':{'필요현금':30000,'총월상환':105},'근거':'현금 여유 우선'}]};
      if(url.pathname==='/api/geocode') {
        await new Promise(r=>setTimeout(r,180));
        data={coords:{A:[37,127],B:[37.1,127.1]}};
      }
      if(url.pathname==='/api/buying-power/scenario') data={ready:true,'상태':'확인 필요','필요대출':20000,'대출가능상한':30000,'필요현금':30000,'부족':0,'월상환':105,'총월상환':105,'대출':20000,'총월상환금리상승':120,
        '월한도비교':{budget:115,excess_won:0,plus_one_excess_won:50000},'잔여현금':5000,'비상자금':3000};
      return route.fulfill({json:data});
    });
    // Real initialization, shared browser storage, synthetic cookies and API responses.
    let account='first', seenScope='';
    const sessionRoutes=async route=>{
      const endpoint=new URL(route.request().url()).pathname;
      if(endpoint==='/api/auth/me')return route.fulfill(account?{json:{
        email:account+'@synthetic.test',session_scope:account,profile:{cohort:'student'},
        admin:false,private_access:false,auction_access:false,features:{}}}:{status:401,json:{auth:false,signup:'closed',public_history:false,recovery:false}});
      if(endpoint==='/api/meta')return route.fulfill({json:{last_date:'2026-12-14',zones:{jeonse_supply:[]}}});
      if(endpoint==='/api/signals')return route.fulfill({json:[]});
      if(endpoint==='/api/auth/logout'||endpoint==='/api/account/logout-all'){
        seenScope=route.request().headers()['x-signal-session'];
        account=account==='first'?'second':'';
        return route.fulfill({json:{ok:true}});
      }
      return route.fallback();
    };
    await page.route('**/api/**',sessionRoutes);
    await page.goto('http://buyer.test/');
    const waitForAccount=scope=>page.waitForFunction(value=>window._signalAppReady&&_tabScope===value,scope);
    await waitForAccount('first');
    await page.evaluate(()=>{
      localStorage.setItem('_cmp',JSON.stringify([{name:'이전 목록',region:'가상구'}]));
      sessionStorage.setItem('listing-compare:other@synthetic.test','["old"]');
      addToCompare('첫 계정 단지','가상구');
      _listingCompareSave(['급매:one']);
    });
    await page.reload();
    await waitForAccount('first');
    assert.deepEqual(await page.evaluate(()=>[cmpList().length,_listingCompareKeys(),localStorage.getItem('_cmp'),
      JSON.stringify(sessionStorage).includes('@synthetic.test')]),[1,['급매:one'],null,false]);
    await Promise.all([page.waitForEvent('load'),page.evaluate(()=>logout())]);
    await waitForAccount('second');
    const priorMaps=calls.filter(path=>path==='/api/listings/all').length;
    await page.evaluate(()=>switchTab('all'));
    await page.locator('#laComplexStart').getByRole('button',{name:'단지 검색'}).click();
    await page.locator('#cxFindDlg[open]').waitFor();
    await page.keyboard.press('Escape');
    assert.equal(await page.locator('#laTypeChips').isVisible(),false);
    assert.equal(calls.filter(path=>path==='/api/listings/all').length,priorMaps);
    assert.equal(seenScope,'first');
    assert.deepEqual(await page.evaluate(()=>[cmpList(),_listingCompareKeys(),document.getElementById('mmTray').textContent.includes('첫 계정')]),
      [[],[],false]);
    await page.evaluate(()=>{addToCompare('두 번째 단지','가상구');_listingCompareSave(['급매:two']);});
    page.once('dialog',dialog=>dialog.accept());
    await Promise.all([page.waitForEvent('load'),page.evaluate(()=>logout(true))]);
    await page.waitForSelector('body[data-auth="1"]');
    assert.equal(seenScope,'second');
    assert.equal(await page.locator('#authToggle').isVisible(),false);
    assert.equal(await page.locator('#authForgot').isVisible(),false);
    assert.equal(await page.locator('.auth-history').isVisible(),false);
    assert.equal(await page.evaluate(()=>Object.keys(sessionStorage).some(k=>k.startsWith('apt-compare:'))),false);
    await page.unroute('**/api/**',sessionRoutes);
    calls.length=0; homeInputs.length=0; eventPayloads.length=0;
    let authAttempts=0;
    await page.route('**/api/auth/me',route=>{
      if(++authAttempts===1)return route.fulfill({status:502,body:'deploying'});
      return route.fallback();
    });
    await page.goto('http://buyer.test/');
    await page.waitForSelector('body[data-auth="1"]');
    assert.equal(authAttempts,2);
    await page.unroute('**/api/auth/me');
    assert.equal(await page.evaluate(()=>document.activeElement.id),'authEmail');
    await page.locator('#authGate').getByRole('heading',{name:'언제, 어디에, 어떤 집을 살까?'}).waitFor();
    await page.keyboard.press('Tab');
    assert.equal(await page.evaluate(()=>document.activeElement.id),'authPw');
    await page.getByRole('button',{name:'비밀번호를 잊으셨나요?'}).click();
    await page.locator('#forgotDlg[open]').waitFor();
    await page.keyboard.press('Escape');
    assert.equal(await page.evaluate(()=>document.activeElement.id),'authForgot');
    await page.route('**/api/operations',route=>route.fulfill({json:{
      recent_jobs:{since:1234567890,items:[{name:'kb',last_attempt:1234567899,
        last_outcome:'complete',complete:2,failed:1,interrupted:0,busy:1}]},
      backup:{configured:false}
    }}));
    await page.evaluate(()=>loadAdminOperations());
    assert.match(await page.locator('#opsSummary').textContent(),/작업 1개.*S3 원격 백업 미설정/);
    assert.match(await page.locator('#opsRows').textContent(),/KB 주간.*완료 2회.*실패 1회.*DB 잠금 실패 1회/);
    await page.unroute('**/api/operations');
    const privateRequests=await page.evaluate(async()=>{
      const seen=[], original=window.fetch;
      window.fetch=async(path,options)=>{
        if(path==='/api/events'||path.startsWith('/api/conclusion')||path.startsWith('/api/tradeup')){
          seen.push({path,method:options?.method,body:JSON.parse(options?.body||'{}')});
          return new Response(JSON.stringify({ready:false}),{status:422});
        }
        return original(path,options);
      };
      const inputs={ccCapital:'34567',ccIncome:'7812',ccRate:'0',tuRegion:'테스트구',tuValue:'46789',tuLtv:'0'};
      const old={};
      try{
        for(const [id,value] of Object.entries(inputs)){
          const el=document.getElementById(id);old[id]=el.value;el.value=value;
        }
        await loadConclusion();await loadTradeup();return seen;
      }finally{
        window.fetch=original;
        for(const [id,value] of Object.entries(old))document.getElementById(id).value=value;
      }
    });
    assert.deepEqual(privateRequests.map(x=>[x.method,x.path]),[
      ['POST','/api/events'],['POST','/api/conclusion'],['POST','/api/tradeup']]);
    assert.deepEqual(privateRequests[0].body.props,{});
    assert.equal(privateRequests[1].body.capital,34567);
    assert.equal(privateRequests[1].body.rate,0);
    assert.equal(privateRequests[2].body.ltv,0);
    await page.evaluate(()=>{
      hideAuthGate(); _profile={'가용자본':30000,'연소득':8000};
      _userEmail='synthetic@example.test'; switchTab('dashboard',true);
      window.addEventListener('hashchange',routeFromHash);
    });
    await page.getByText('호가단지',{exact:true}).waitFor();
    await page.route('**/api/cycle?*',route=>route.fulfill({json:{region:'서울',status:'held',phase:null,
      observed_phase:'상승기',asof:'2026-10-01',reason:'KB 주간 자료를 다시 확인해야 합니다.'}}));
    await page.evaluate(()=>{
      document.getElementById('cycleGraph').innerHTML='<svg></svg>';
      document.getElementById('cycleInsight').innerHTML='이전 해석';
      loadCycle();
    });
    await page.locator('#cycleNow').getByText('현재 국면 판단 보류').waitFor({state:'attached'});
    assert.match(await page.locator('#cycleNow').textContent(),/마지막 계산 국면 · 상승기.*과거 참고/);
    assert.equal(await page.locator('#cycleGraph svg').count(),0);
    assert.equal(await page.locator('#cycleInsight').textContent(),'');
    await page.unroute('**/api/cycle?*');
    await page.route('**/api/cycle?*',async route=>{
      const region=new URL(route.request().url()).searchParams.get('region');
      if(region==='서울'){
        await new Promise(resolve=>setTimeout(resolve,120));
        return route.fulfill({json:{region,status:'ready',phase:'상승기',asof:'2026-10-12',reasons:[]}});
      }
      return route.fulfill({json:{region,status:'held',phase:null,observed_phase:'관망',
        asof:'2026-10-01',reason:'경기 자료 확인 필요'}});
    });
    await page.evaluate(async()=>{
      const selector=document.getElementById('cycleRegion');
      selector.value='서울'; const first=loadCycle();
      selector.value='경기'; const second=loadCycle();
      await Promise.all([first,second]);
    });
    assert.match(await page.locator('#cycleNow').textContent(),/경기 자료 확인 필요/);
    assert.doesNotMatch(await page.locator('#cycleNow').textContent(),/현재 국면.*상승기/);
    await page.unroute('**/api/cycle?*');
    await page.evaluate(()=>{document.getElementById('cycleRegion').value='서울';});
    assert.equal(await page.locator('#dashNotify').getByRole('button',{name:'텔레그램 연결'}).count(),0);
    await page.getByRole('button',{name:'이용 가이드',exact:true}).click();
    await page.locator('.guide h2').waitFor();
    assert.equal(await page.locator('.guide button').count(),8);
    await page.locator('.guide').getByRole('button',{name:/홈 · 지금 시장/}).press('Enter');
    await page.locator('#marketBrief').waitFor();
    assert.deepEqual(await page.locator('.tabs [data-group]').allTextContents(),['홈','지역 흐름','매물 찾기','비교함']);
    assert.equal(await page.evaluate(()=>weeklyObservationCurrent({as_of:'2026-12-07',stale_days:9,
      kb_window:{asof:'2026-12-07',current:true}})),true);
    assert.equal(await page.evaluate(()=>weeklyObservationCurrent({as_of:'2026-12-07',stale_days:11,
      kb_window:{asof:'2026-12-07',current:false}})),false);
    assert.equal(await page.evaluate(()=>_moverRow({region:null,label:'수급'})),'');
    // The first paint must keep every navigation label and SVG intact without journey.css.
    for(const disabled of [true,false]){
      await page.evaluate(value=>{document.querySelector('link[href="/assets/journey.css"]').disabled=value;},disabled);
      for(const width of [320,390,760,768]){
        await page.setViewportSize({width,height:800});
        const tabs=await page.evaluate(()=>[...document.querySelectorAll('body > header nav [data-group]')].map(button=>{
          const svg=button.querySelector('svg'), icon=svg.getBoundingClientRect();
          const range=document.createRange();
          range.selectNodeContents(button.lastChild);
          const text=range.getBoundingClientRect(), rect=button.getBoundingClientRect();
          const style=getComputedStyle(svg);
          return {
            label:range.toString(), visible:text.width>0 && text.left>=rect.left-1 && text.right<=rect.right+1 &&
              text.bottom<=rect.bottom+1 && rect.left>=0 && rect.right<=innerWidth+1 && range.getClientRects().length===1,
            icon:innerWidth>760 ? style.display==='none' :
              icon.width===22 && icon.height===22 && style.stroke!=='none' && icon.bottom+1<=text.top &&
              icon.top>=rect.top && Math.abs(icon.left+icon.width/2-text.left-text.width/2)<1.5,
          };
        }));
        assert.deepEqual(tabs.map(t=>t.label),['홈','지역 흐름','매물 찾기','비교함']);
        assert(tabs.every(t=>t.visible && t.icon),`navigation at ${width}px, disabled=${disabled}: ${JSON.stringify(tabs)}`);
      }
    }
    // Catch accidental hiding of nested controls and overflow with long account names.
    for(const viewport of [180,320,360,760,768,1280]){
      await page.setViewportSize({width:viewport,height:800});
      const account=page.getByRole('button',{name:'계정 메뉴'});
      await account.click({timeout:2500});
      assert.equal(await account.getAttribute('aria-expanded'),'true');
      const layout=await page.evaluate(()=>{
        const menu=document.getElementById('acctMenu'), email=document.getElementById('acctEmail');
        const previous=email.textContent;
        email.textContent='long-account-name'.repeat(4)+'@example.org';
        const rect=menu.getBoundingClientRect();
        const out={
          inBounds:rect.left>=-1 && rect.right<=innerWidth+1 && menu.scrollWidth<=menu.clientWidth+1,
          scroll:document.documentElement.scrollWidth,
          nav:[...document.querySelectorAll('header nav [data-group]')].map(b=>{
            const r=b.getBoundingClientRect();
            return r.left>=0 && r.right<=innerWidth && r.height>=48 &&
              (innerWidth<=760 ? r.top>=innerHeight-70 && r.bottom<=innerHeight : r.top<80);
          }),
          touch:['acctBtn','alertBtn','date'].every(id=>{
            const r=document.getElementById(id).getBoundingClientRect();
            return r.width>=48 && r.height>=48;
          }),
          grids:['.dash-primary','.dash-layout'].map(sel=>getComputedStyle(document.querySelector(sel)).gridTemplateColumns.split(' ').length),
          title:parseFloat(getComputedStyle(document.querySelector('#view-dashboard .page-head')).fontSize),
        };
        email.textContent=previous;
        return out;
      });
      assert(layout.nav.length===4 && layout.nav.every(Boolean) && layout.inBounds && layout.touch && layout.scroll<=viewport && layout.title>=22 && layout.title<=26,
        'home header at '+viewport+': '+JSON.stringify(layout));
      assert.deepEqual(layout.grids,viewport>760?[2,2]:[1,1]);
      await page.keyboard.press('Escape');
      assert.equal(await account.getAttribute('aria-expanded'),'false');
      assert(await page.locator('#acctMenu').isHidden());
      assert.equal(await page.evaluate(()=>document.activeElement.id),'acctBtn');
    }
    await page.setViewportSize({width:360,height:800});
    for(const [id,title] of [['dashCxWrap','관심단지 변화'],['dashFavRegionWrap','관심 지역'],
                            ['dashWeeklyWrap','이번 주 변화'],['dashPlanWrap','지금 확인할 일']]){
      const heading=page.locator('#'+id).getByRole('heading',{name:title,exact:true});
      assert.equal(await heading.count(),1,'one visible heading per card: '+title);
      assert(await heading.isVisible());
    }
    await page.evaluate(()=>{
      allSignals=['테스트구','옆구','동작구','서초구','강서구','광진구'].map((region,i)=>({
        region,region_id:'kb:111'+(4+i)+'000000',group:'서울',signal:'STRONG_BUY',
        display_signal:['STRONG_BUY','BUY','BUY','WATCH','SELL_RISK','STRONG_BUY'][i],
        passed_drivers:i?['buyer_interest','jeonse_pressure']:['buyer_interest','jeonse_pressure','sale_momentum'],
        assessment_status:i===5?'held':'ready',매매4주:[.083,.025,.035,-.01,-.04,.2][i],전세4주:.01+i*.01}));
      meta={last_date:'2026-09-21',zones:{}};
      renderMarketBrief();
    });
    await page.locator('#briefCycle svg').waitFor();
    assert.equal(await page.locator('#briefCycle rect').count(),12);
    assert(await page.locator('#marketBrief').evaluate(el=>{
      const [overview,districts]=el.children;
      return getComputedStyle(overview).backgroundColor!==getComputedStyle(districts).backgroundColor &&
        districts.getBoundingClientRect().top-overview.getBoundingClientRect().bottom>=15;
    }));
    const scrub=page.locator('#briefCycle .week-scrub');
    const currentLabel=await scrub.getAttribute('aria-valuetext');
    await scrub.press('ArrowLeft');
    const priorLabel=await scrub.getAttribute('aria-valuetext');
    assert.notEqual(priorLabel,currentLabel);
    assert.equal(await page.locator('#briefCycle .is-current title').textContent(),priorLabel);
    assert.ok((await page.locator('#briefCycle figcaption b').innerText()).includes(priorLabel.split(' ')[1]));
    const barBox=await scrub.boundingBox();
    await scrub.click({position:{x:barBox.width/24,y:barBox.height/2}});
    assert.equal(await scrub.inputValue(),'0');
    await scrub.press('End');
    assert.equal(await scrub.getAttribute('aria-valuetext'),currentLabel);
    assert.match(await page.locator('#briefCycle h3').innerText(),/서울.*가격 하락폭 축소/);
    assert.match(await page.locator('#briefCycle figcaption').innerText(),/아파트 매매가격지수.*전주 대비/s);
    assert.match(await page.locator('#briefCycle .brief-lead').textContent(),/현재 시장 · 최근 12회.*조기 변화상승.*거래량활발.*1.25배/);
    const rotationLines=page.locator('#briefCycle .tier-line');
    assert.equal(await rotationLines.count(),2);
    assert.match(await rotationLines.first().textContent(),/서울 25구.*3단계 · 복합 경고.*-0.43%.*[+]2.00%.*거래 위축/);
    assert.match(await rotationLines.last().textContent(),/수도권 전체.*역전 없음.*거래량 0.803배/);
    assert(await rotationLines.evaluateAll(rows=>rows.every(row=>row.scrollWidth<=row.clientWidth+1)));
    // Exercise matched, held and out-of-scope areas using the shipped district boundaries.
    await page.evaluate(geo=>{
      window.__atlasSaved={allSignals,_uvGeo};
      _uvGeo=geo;
      allSignals=allSignals.map((row,i)=>({...row,region_id:'kb:'+['11140','11110','11590','11650','11500','11215'][i]+'00000'}));
      renderBriefDistricts();
    },JSON.parse(fs.readFileSync(path.join(__dirname,'../src/realty_signal/web/sudo_gu.geojson'),'utf8')));
    await page.locator('#atlasMap path[data-index]').first().waitFor({state:'attached'});
    assert.equal(await page.locator('#atlasMap path[data-index]').count(),6);
    const heldMap=page.locator('#atlasMap path.unknown[data-index]');
    assert.equal(await heldMap.count(),1);
    assert.match(await heldMap.textContent(),/광진구 자료 미확인/);
    await heldMap.dispatchEvent('click');
    assert.match(await page.locator('.district-row[aria-expanded=true]').textContent(),/광진구/);
    assert.doesNotMatch(await page.locator('#atlasReadout').textContent(),/0.200/);
    await page.evaluate(()=>{brief.selected=null;brief.more=false;});
    const mode=n=>page.locator('#atlasModes [data-mode="'+n+'"]');
    await mode(59).click();
    const pricedDistrict=page.locator('#atlasMap path.level-2');
    await pricedDistrict.waitFor({state:'attached'});
    assert.equal(await page.locator('#atlasMap path[class*="level-"]').count(),1);
    await pricedDistrict.dispatchEvent('click');
    await page.locator('#atlasSample > b').filter({hasText:'5억원'}).waitFor();
    assert.match(await page.locator('#atlasSample').textContent(),/10\.05 07:30 집계/);
    assert.equal(await page.locator('#atlasSample .atlas-months span').count(),6);
    assert.deepEqual(await page.locator('#atlasSample .atlas-months b').allTextContents(),['—','—','—','—','—','5.0']);
    await mode(84).click();
    await page.locator('#atlasSample > b').filter({hasText:'8억원'}).waitFor();
    const currentPrice=page.locator('#briefDistricts .district-row[aria-expanded=true] .district-price');
    assert.equal(await currentPrice.textContent(),'84㎡ · 8억원');
    await page.locator('#atlasSample button').click();
    assert.equal(await page.evaluate(()=>document.activeElement.getAttribute('aria-expanded')),'true');
    await page.locator('#districtDetail [data-area="59"]').click();
    await page.locator('#atlasSample > b').filter({hasText:'5억원'}).waitFor();
    assert.equal(await currentPrice.textContent(),'59㎡ · 5억원');
    assert.equal(await mode(59).getAttribute('aria-pressed'),'true');
    let releaseTrade;
    holdTrade=new Promise(resolve=>{releaseTrade=resolve;});
    await page.locator('.district-row').filter({hasText:'동작구'}).click();
    await page.locator('#atlasSample').getByText(/동작구 59㎡ · 실거래 조회 중/).waitFor();
    assert.match(await currentPrice.textContent(),/조회 중/);
    holdTrade=null;
    releaseTrade();
    await page.locator('#atlasSample').getByText(/동작구 59㎡ · 표본 부족/).waitFor();
    await mode(84).click();
    await mode(0).click();
    await page.locator('#atlasSample').waitFor({state:'hidden'});
    assert.equal(await page.locator('.district-price').count(),0);
    await page.evaluate(()=>{
      ({allSignals,_uvGeo}=window.__atlasSaved);
      brief.selected=null;brief.more=false;renderBriefDistricts();
    });
    assert.equal(await page.locator('#briefDistricts .district-row').count(),5);
    await page.locator('#briefMore').click();
    const heldDistrict=page.locator('.district-row').filter({hasText:'광진구'});
    assert.match(await heldDistrict.textContent(),/판단 보류/);
    assert.doesNotMatch(await heldDistrict.textContent(),/강력매수|0.200/);
    await page.evaluate(()=>{
      const row=allSignals.find(r=>r.region==='광진구');
      window.__previousDistrict={...row};
      Object.assign(row,{display_signal:'HELD',risk_flags:['source_stale'],last_published:{
        grade:'WATCH',watch_detail:{code:'cooling',reason:'주당 상승률 둔화'},assessment_id:'issued',region_id:row.region_id,asof:meta.last_date}});
      renderBriefDistricts();
    });
    assert.match(await page.locator('#districtAsOf').textContent(),/직전 발표분.*2026-09-21/);
    assert.match(await heldDistrict.textContent(),/관망.*상승세 둔화.*0.200/);
    assert(await heldDistrict.evaluate(el=>el.scrollWidth<=el.clientWidth+1));
    assert.equal(await page.evaluate(()=>safeMarketSignal('광진구')),'HELD');
    await page.evaluate(()=>{
      allSignals=allSignals.map(row=>row.region==='광진구'?window.__previousDistrict:row);
      renderBriefDistricts();
    });
    await page.locator('#briefScopes').getByText('경기',{exact:true}).click();
    await page.locator('#briefCycle').getByText(/KB 주간 발표 대기.*05.22 09:10.*30분/).waitFor();
    assert.match(await page.locator('#briefCycle .published-flow').textContent(),/직전 흐름 상승폭 둔화.*2026-05-11 기준/);
    await page.locator('#briefCycle button').click();
    await page.locator('#cycleNow').getByText('KB 주간 발표 대기',{exact:true}).waitFor();
    assert.match(await page.locator('#cycleNow').textContent(),/월요일.*금요일/);
    await page.keyboard.press('Escape');
    assert.equal(await page.locator('#briefCycle svg').count(),0);
    assert.equal(await rotationLines.count(),1);
    assert.match(await rotationLines.first().textContent(),/수도권 전체.*당시 역전 없음/);
    assert.equal(await rotationLines.first().getAttribute('data-level'),'past');
    assert.equal(await page.locator('#districtAtlas').isVisible(),false);
    await page.locator('#briefScopes').getByText('서울',{exact:true}).click();
    await page.locator('#briefCycle svg').waitFor();
    await page.locator('#briefCycle button').click();
    await page.locator('#cycleGraph svg').waitFor();
    assert.equal(await page.locator('#cycleGraph rect').count(),12);
    assert.equal(await page.locator('#cycleNow .tier-bands > div').count(),10);
    await page.locator('#cycleNow .tier-help summary').click();
    assert.match(await page.locator('#cycleNow .tier-help').innerText(),/3단계 · 복합 경고.*80% 미만/);
    assert.match(await page.locator('#cycleNow').textContent(),/-0.096%.*-0.040%/);
    assert.match(await page.locator('#cycleNow').textContent(),/현재 시장하락폭 축소.*조기 변화상승.*거래량활발.*375건/);
    assert.match(await page.locator('#cyclePhases').textContent(),/거래가 위축.*2회부터.*35일/);
    assert.match(await page.locator('#cyclePhases').textContent(),/8회씩.*26회 평균.*20회 미만/);
    await page.keyboard.press('Escape');
    const homeOrder=await page.evaluate(()=>Object.fromEntries(
      ['dashPlanWrap','dashWeeklyWrap','dashCxWrap','dashFavRegionWrap']
        .map(id=>[id,document.getElementById(id).getBoundingClientRect().top])));
    assert(homeOrder.dashPlanWrap<homeOrder.dashCxWrap);
    assert(homeOrder.dashWeeklyWrap<homeOrder.dashFavRegionWrap);
    await page.locator('#alertBtn').click();
    await page.locator('#alertFeed .alerts-empty').waitFor();
    assert.equal(await page.locator('#alertSettings').isVisible(),false);
    await page.getByRole('button',{name:'알림 설정',exact:true}).click();
    await page.locator('#alertsDlg #tgBox').getByRole('button',{name:'텔레그램 연결'}).waitFor();
    assert.equal(await page.locator('#alertsDlg').evaluate(el=>el.open),true);
    assert.equal(await page.locator('#alertSettings input').count(),11);
    assert.equal(await page.locator('#tgBox .tg-status').textContent(),'연결 안 됨');
    await page.locator('#apPresaleWeek').check();
    await page.locator('#alertView').click();
    await page.locator('#alertFeed .alerts-empty').waitFor();
    await page.locator('#alertView').click();
    assert(await page.locator('#apPresaleWeek').isChecked());
    await page.route('**/api/alerts/prefs',route=>route.fulfill({status:503,json:{ok:false}}));
    await page.locator('#alertSettings .alert-save button').click();
    await page.locator('#alertSaved').getByText(/저장하지 못했습니다/).waitFor();
    await page.unroute('**/api/alerts/prefs');
    await page.route('**/api/alerts/prefs',route=>route.fulfill({json:{ok:true}}));
    const prefRequest=page.waitForRequest('**/api/alerts/prefs');
    await page.locator('#alertSettings .alert-save button').click();
    const savedPrefs=(await prefRequest).postDataJSON().prefs;
    assert.equal(savedPrefs.presale_week_before,true);
    assert.equal(savedPrefs.presale_day_before,false);
    assert.equal(savedPrefs.timing_min,70);
    await page.locator('#alertSaved').getByText('저장했습니다.').waitFor();
    await page.unroute('**/api/alerts/prefs');
    await page.locator('#alertsDlg').getByRole('button',{name:'알림 닫기'}).click();
    const seenBefore=calls.filter(x=>x==='/api/alerts/seen').length;
    await page.evaluate(()=>openTelegramConnect());
    assert(await page.locator('#tgBox button').evaluate(el=>el===document.activeElement));
    await page.keyboard.press('Escape');
    await page.route('**/api/alerts',route=>route.fulfill({status:503,json:{}}));
    await page.locator('#alertBtn').click();
    await page.locator('#alertsBody [role=alert]').waitFor();
    assert.equal(calls.filter(x=>x==='/api/alerts/seen').length,seenBefore);
    await page.unroute('**/api/alerts');
    await page.locator('#alertsBody').getByText('다시 시도').click();
    await page.locator('#alertFeed .alerts-empty').waitFor();
    await page.keyboard.press('Escape');
    // Same KB release across several favorites. A date is shared but each action keeps its own code.
    await page.route('**/api/alerts',route=>route.fulfill({json:{
      region_events:['중랑구','광명시','마포구','성남시 수정구','제주시','창원시 마산합포구','부산진구'].map((region,i)=>({
        subject_type:'region',seen:i>1,payload:{region,region_id:'kb:synthetic'+i,
          asof:i<5?'2026-12-07':'2026-11-30',old_grade:'판정 보류',new_grade:i===1?'관망':'매수',
          changed_reasons:i===0?[
            {id:'jeonse_pressure',old:170.7,new:160.3},{id:'buyer_interest',old:52.8,new:46.1},
            {id:'buyer_balance',old:52.8,new:46.1},{id:'sale_momentum',old:0.08,new:0.12}
          ]:[{id:'jeonse_pressure',label:'전세수급 압력'},{id:'buyer_interest',label:'매수심리의 자체 관찰선'}],
          method_changed:i===5}
      })),watch_events:[{kind:'listing_price',subject_type:'listing',subject_key:'synthetic',
        payload:{name:'테스트 아파트',region:'서울 중랑구',old_price:50000,new_price:48000},created_at:1780000000}],
      prefs:{},digest:[],unread:3}}));
    await page.route('**/api/alerts/track-record',route=>route.fulfill({json:{
      ok:true,track_record:{scored:90,pending:88,hit_rate:48.9}}}));
    await page.locator('#alertBtn').click();
    const inbox=page.locator('#alertsDlg');
    await inbox.locator('.alert-fold summary').waitFor();
    assert.equal(await inbox.locator('.alert-fold[open]').count(),0);
    assert.equal(await inbox.locator('.alert-date:visible').count(),1);
    assert.equal(await inbox.locator('[data-alert-region]:visible').count(),5);
    assert.equal(await inbox.locator('[data-alert-region] .alert-new').count(),2);
    assert.match(await inbox.locator('[data-alert-region] .alert-change').first().textContent(),/판정 재개 · 매수/);
    assert.match(await page.evaluate(()=>regionAlert({payload:{old_grade:'매수',new_grade:'관망'}})),/매수 → .*관망/);
    const notes=inbox.locator('[data-alert-region] .alert-note');
    assert.deepEqual(await notes.first().locator('.metric-long').allTextContents(),
      ['전세수급지수 하락','매수우위지수 하락','4주 평균 가격 변동률 상승']);
    assert.deepEqual(await notes.nth(1).locator('.metric-long').allTextContents(),['전세수급지수 변화','매수우위지수 변화']);
    assert.equal(await inbox.locator('.alert-group').first().locator('button.btn').count(),0);
    assert.equal(await inbox.locator('#alertFeed').getByText(/발행 당시 신호입니다/).count(),1);
    for(const width of [1280,549,390,320,180]){
      await page.setViewportSize({width,height:width===549?676:800});
      assert.equal(await inbox.getByRole('button',{name:/중랑구.*전세수급지수 하락.*매수우위지수 하락.*4주 평균 가격 변동률 상승/}).count(),1);
      if(width>=320) assert.equal(await notes.first().locator('.alert-metric').evaluateAll(items=>
        new Set(items.map(el=>el.getBoundingClientRect().top)).size),1,'one line of indicators at '+width);
      const metrics=await inbox.evaluate(dialog=>{
        const body=dialog.querySelector('#alertsBody'),head=dialog.querySelector('.alerts-head');
        const row=body.querySelector('[data-alert-region]');
        const top=head.getBoundingClientRect().top;
        body.scrollTop=body.scrollHeight;
        const fixed=top===head.getBoundingClientRect().top;
        body.scrollTop=0;
        const style=getComputedStyle(row);
        return {fits:body.scrollWidth<=body.clientWidth+1&&dialog.scrollWidth<=dialog.clientWidth+1,
          fixed,room:parseFloat(style.paddingTop)>=16&&parseFloat(style.paddingBottom)>=16,
          divided:parseFloat(getComputedStyle(row.nextElementSibling).borderTopWidth)>=1,
          scroll:body.scrollHeight>body.clientHeight};
      });
      assert.deepEqual(metrics,{fits:true,fixed:true,room:true,divided:true,scroll:true},'alerts width '+width+' '+JSON.stringify(metrics));
      if(process.env.SIGNAL_ALERT_SCREENSHOTS)
        await inbox.screenshot({path:path.join(process.env.SIGNAL_ALERT_SCREENSHOTS,'alerts-'+width+'.png')});
    }
    await page.setViewportSize({width:360,height:800});
    await inbox.locator('.alert-group summary').click();
    await inbox.locator('.alert-warning').waitFor();
    assert.equal(await inbox.locator('.alert-date:visible').count(),2);
    const scrollTop=await inbox.locator('#alertsBody').evaluate(el=>el.scrollTop);
    await inbox.locator('#alertView').click();
    await inbox.locator('#tgBox button').waitFor();
    assert.equal(await inbox.locator('#alertsBody').evaluate(el=>el.scrollTop),0);
    if(process.env.SIGNAL_ALERT_SCREENSHOTS)
      await inbox.screenshot({path:path.join(process.env.SIGNAL_ALERT_SCREENSHOTS,'alerts-settings.png')});
    await inbox.locator('#alertView').click();
    assert.equal(await inbox.locator('#alertsBody').evaluate(el=>el.scrollTop),scrollTop);
    await page.keyboard.press('Escape');
    await page.unroute('**/api/alerts');
    await page.unroute('**/api/alerts/track-record');
    assert.match(await page.locator('#dashCxWrap').textContent(),/테스트구/);
    assert.match(await page.locator('#dashCxWrap').textContent(),/새 실거래/);
    assert.equal(await page.locator('#dashCxWrap [data-complex-index]').first().textContent(),'호가단지',
      'changed favorite complexes are prioritized ahead of unchanged ones');
    assert.match(await page.locator('#dashCxWrap').textContent(),/관심단지 전체 6곳 보기/);
    assert.equal(await page.locator('#dashCxWrap [data-complex-index]').count(),6,
      'the full list is available inside progressive disclosure');
    assert.equal(await page.locator('#dashCxWrap').evaluate(el=>!!el.closest('details')),false);
    assert.equal(calls.includes('/api/complex-watch'),true,'favorite complexes are loaded for the home');
    assert.equal(calls.includes('/api/asks'),false,'budget candidates are not loaded on the home');
    for(const url of ['/api/regime','/api/news','/api/shortlist']) assert(!calls.includes(url),`eager hidden source ${url}`);
    const width=await page.evaluate(()=>({viewport:innerWidth,body:document.body.scrollWidth,root:document.documentElement.scrollWidth}));
    assert(width.body<=width.viewport && width.root<=width.viewport,JSON.stringify(width));
    await page.locator('#date').click();
    await page.locator('#freshBox').getByText(/관측 12일 전/).waitFor();
    assert.match(await page.locator('#freshBox').textContent(),/관측 2026-09-21 · 최종 수집 1시간 전/);
    assert.match(await page.locator('#freshBox').textContent(),/최신 공표를 확인하기 전까지/);
    assert.match(await page.locator('#freshBox').textContent(),/다음 조회 시 갱신/);
    assert.match(await page.locator('#freshBox').textContent(),/12시간 전 · 목록 갱신 지연 · 일부 페이지만 수집/);
    assert.match(await page.locator('#freshBox').textContent(),/수집 미연결/);
    assert.match(await page.locator('#freshBox').textContent(),/3개월 전 · 갱신 필요/);
    assert.match(await page.locator('#freshBox').textContent(),/일부 지역 수집 중단/);
    assert.match(await page.locator('#freshBox').textContent(),/일부 지역 집계 지연/);
    assert.match(await page.locator('#freshBox').textContent(),/10분 뒤부터 자동 재시도 · 최근 7일 3회 중 미완료 1회/);
    assert.match(await page.locator('#freshBox').textContent(),/최근 수집 확인에서도 새 관측일이 없었습니다/);
    assert.match(await page.locator('#sourceAsOf').textContent(),/KB 기준 2026-09-21/);
    await page.keyboard.press('Escape');
    await page.locator('#dashMarketExtra > summary').click();
    await page.waitForFunction(()=>document.getElementById('dashRegimeWrap').textContent.length>0);
    await page.locator('#dashIssuesWrap').getByText(/이전에 확인한 기사만/).waitFor();
    assert.equal(await page.locator('#dashIssuesWrap a').count(),1);
    assert.match(await page.locator('#dashIssuesWrap a').textContent(),/<b>이전 기사<\/b>/);
    assert.equal(calls.filter(x=>x==='/api/regime').length,1);
    await page.locator('#dashMarketExtra > summary').click();
    await page.locator('#dashMarketExtra > summary').click();
    assert.equal(calls.filter(x=>x==='/api/regime').length,1);
    assert.equal(calls.filter(x=>x==='/api/shortlist').length,0);
    await page.evaluate(()=>openComplex('테스트단지','테스트구',null,'kb:1114000000',114));
    await page.locator('#cxPrices').getByText(/면적대의 거래가 없어요/).waitFor();
    assert.equal(await page.locator('#cxQuoteArea').inputValue(),'');
    assert.equal(await page.locator('#cxTxCosts [data-tx-costs]').count(),0);
    await page.locator('#cxQuoteArea').selectOption('84.9');
    await page.locator('#cxPrices .btn.primary').waitFor();
    await page.keyboard.press('Escape');
    const district=page.locator('.district-row').filter({hasText:'테스트구'});
    await district.click();
    assert.match(await page.locator('#districtDetail').textContent(),/강력매수 · 3개 중 3개 충족/);
    await page.locator('#districtSales [data-complex]').waitFor();
    await page.locator('#districtAsks button').getByText(/84.63㎡/).waitFor();
    await page.locator('[data-area="59"]').click();
    await page.locator('[data-area="84"]').click();
    await page.locator('[data-area="59"]').click();
    await page.locator('#districtAsks button').getByText(/58.59㎡/).waitFor();
    await page.locator('#districtAsks button').click();
    await page.locator('#hcHomes').getByText(/한방 호가/).waitFor();
    assert.deepEqual(await page.evaluate(()=>[saleDistrict.code,saleArea]),['11140',59]);
    await page.locator('.tabs [data-group="home"]').click();
    if(await district.getAttribute('aria-expanded')!=='true')await district.click();
    await page.locator('[data-area="84"]').click();
    await page.locator('#districtAsks button').getByText(/84.63㎡/).waitFor();
    await page.locator('#districtAsks button').click();
    await page.locator('#hcResult table').first().waitFor();
    const cards=await page.locator('#hcHomes .hc-row').evaluateAll(rows=>rows.map(row=>row.offsetTop));
    assert.equal(cards.length,2);
    assert.equal(cards[0],cards[1],'compare both prices on one row on mobile');
    assert.deepEqual(await page.evaluate(()=>manualHomes.map(h=>[h.asking,h.exclusive_m2,h.floor])),
      [[32000,58.59,12],[48000,84.63,8]]);
    assert.match(await page.locator('#hcResult thead').first().textContent(),/58.59㎡ · 12층.*84.63㎡ · 8층/);
    await page.locator('#hcHomes button').last().click();
    await page.locator('#hcHomes button').click();
    await page.locator('.tabs [data-group="home"]').click();
    if(await district.getAttribute('aria-expanded')!=='true')await district.click();
    await page.locator('[data-area="59"]').click();
    await page.locator('#districtSales').getByText(/부족해요/).waitFor();
    assert.equal(await page.locator('#districtSales [data-complex]').count(),0);
    await page.locator('[data-area="84"]').click();
    await page.locator('#districtSales [data-complex]').click();
    await page.locator('#cxPrices .btn.primary').waitFor();
    assert.match(await page.locator('#districtSales').textContent(),/이번 달은 신고 중/);
    assert.match(await page.locator('#cxPricing').textContent(),/실거래 집계 2026-12-16.*2026-12까지 조회\(신고 중\)/);
    const priceLayout=await page.evaluate(()=>{
      const sel=document.getElementById('cxQuoteArea'), style=getComputedStyle(sel);
      const body=document.getElementById('cxBody');
      return {spacing:parseFloat(style.paddingRight),arrow:style.backgroundImage.includes('svg'),
        overflow:body.scrollWidth>body.clientWidth+1,price:body.querySelector('[data-tx-costs]')?.dataset.price};
    });
    assert.deepEqual(priceLayout,{spacing:40,arrow:true,overflow:false,price:'48000'});
    assert.doesNotMatch(await page.locator('#cxPrices').textContent(),/59.9㎡/);
    assert.equal(await page.locator('#cxQuoteDetails').evaluate(el=>el.open),false);
    await page.locator('#cxPrices .btn.primary').click();
    await page.locator('#hcHomes').getByText(/한방 호가/).waitFor();
    assert.equal(await page.evaluate(()=>manualHomes[0].asking),48000);
    await page.locator('#hcHomes button').click();
    await page.route('**/asking?*',route=>route.fulfill({json:{status:'personal_only',items:[]}}));
    await page.evaluate(()=>openComplex('테스트단지','테스트구',null,'kb:1114000000'));
    await page.locator('#cxPrices').getByText(/지정 계정/).waitFor();
    const previous=quotePayloads.length;
    await page.locator('#cxPrices').getByText('이 금액으로 가정').click();
    await page.locator('#hcResult table').first().waitFor();
    assert.match(await page.locator('#hcResult table').first().textContent(),/비교 가격/);
    assert.equal(quotePayloads.length,previous,'median is never submitted as an asking price');
    await page.locator('#hcHomes button').click();
    await page.unroute('**/asking?*');
    await page.getByRole('button',{name:'비교함',exact:true}).click();
    await page.locator('#homeCompare').getByRole('button',{name:'단지 찾기',exact:true}).click();
    await page.locator('#cxFindInput').fill('테스트단지');
    await page.locator('#cxFindInput').press('Enter');
    await page.locator('#cxFindResults .hc-pick').waitFor();
    assert.equal(await page.locator('#cxFindResults img').count(),0);
    await page.locator('#cxFindResults .hc-pick').press('Enter');
    await page.locator('#cxQuoteDetails > summary').click();
    await page.locator('#cxQuoteAmount').fill('48000');
    await page.locator('#cxAddHome').click();
    await page.locator('#hcHomes').getByText(/2,000만원 낮음/).waitFor();
    await page.locator('#homeCompare').getByRole('button',{name:'단지 찾기',exact:true}).click();
    await page.locator('#hcManual summary').click();
    await page.locator('#hcManualForm select').selectOption('kb:1114000000');
    await page.locator('#hcManualForm input[name=complex]').fill('비공개예시집');
    await page.locator('#hcManualForm input[name=asking]').fill('50000');
    await page.locator('#hcManualForm input[name=area]').fill('59.98');
    await page.locator('#hcManualForm button').click();
    await page.locator('#hcResult').getByText(/예시 금리 연 4.20%/).waitFor();
    assert.equal(await page.locator('#hcFinance input[name=years]').getAttribute('placeholder'),'30');
    await page.locator('#hcFinance input[name=rate]').fill('4.00');
    assert.equal(await page.locator('#hcResult table').count(),0,'edited terms must not show old results');
    await page.locator('#hcFinance button').click();
    await page.locator('#hcResult').getByText(/직접 입력 연 4.00%/).waitFor();
    assert.match(await page.locator('#hcResult').textContent(),/월 상환액 A가 20만원 적음/);
    assert.match(await page.locator('#hcResult').textContent(),/금리 1%p 상승 시에도 한도 이내.*상승 시 13만원 초과/);
    assert.deepEqual(homeInputs.at(-1).homes.map(h=>h.exclusive_m2),[84.9,59.98]);
    assert.equal(homeInputs.at(-1).rate,0.04);
    assert.equal(await page.evaluate(()=>JSON.stringify([localStorage,sessionStorage,location.href]).includes('비공개예시집')),false);
    for(const width of [180,360,1280]){
      await page.setViewportSize({width,height:800});
      const size=await page.locator('#homeCompare').evaluate(e=>[e.scrollWidth,e.clientWidth]);
      assert(size[0]<=size[1]+1,'compare overflow '+width+' '+size);
    }
    await page.setViewportSize({width:360,height:800});
    await page.locator('#hcHomes button').last().click();
    await page.locator('#hcHomes button').click();
    assert.equal(await page.locator('#hcResult').textContent(),'');
    await page.getByRole('button',{name:'관심 지도',exact:true}).click();
    assert.equal(new URL(page.url()).hash,'#mymap');
    assert.match(await page.locator('#myMapGuide').textContent(),/비교를 시작/);
    assert.match(await page.locator('#mmTray').textContent(),/비교에 넣은 단지/);
    await page.getByRole('button',{name:'내 조건',exact:true}).click();
    assert.equal(new URL(page.url()).hash,'#mypage');
    assert.equal(await page.locator('#mp_capital').isVisible(),true);
    assert.equal(await page.locator('#mp_income').isVisible(),true);
    const initialCash=await page.locator('#mp_capital').inputValue();
    await page.locator('#mp_capital').fill('25000');
    assert.equal(await page.locator('#cashAmount').innerText(),'2억 5,000만원');
    await page.locator('#mp_capital').fill('');
    assert.equal(await page.locator('#cashAmount').textContent(),'');
    await page.locator('#mp_capital').fill('25000');
    const savedProfile=await page.evaluate(()=>JSON.stringify(_profile));
    let saveAttempts=0;
    const failSave=async route=>{
      saveAttempts++;
      assert.equal(route.request().method(),'PUT');
      assert.equal(route.request().postDataJSON().주택수,null);
      await route.fulfill({status:503,json:{ok:false}});
    };
    await page.route('**/api/profile',failSave);
    await page.locator('#mpSave').click();
    await page.locator('#mpSaveStatus').getByText(/저장을 확인하지 못했어요/).waitFor();
    assert.equal(saveAttempts,1);
    assert.equal(await page.evaluate(()=>JSON.stringify(_profile)),savedProfile);
    assert.equal(await page.locator('#mpSave').isEnabled(),true);
    assert.equal(await page.locator('#mp_capital').inputValue(),'25000');
    await page.unroute('**/api/profile',failSave);
    const saveResult=await page.evaluate(async()=>{
      const prev=_profile, reload=loadData, request=window.fetch;
      try{
        window.fetch=(url,init)=>url==='/api/profile'?Promise.resolve(new Response('{"ok":true}')):request(url,init);
        loadData=()=>{};
        await saveMyPage();
        return {cash:_profile.가용자본, summary:document.querySelector('#mp_summary').textContent,
          types:teukgong({..._profile, 생애최초:1, 세대주:1}).filter(t=>t.ok)};
      }finally{
        _profile=prev; loadData=reload; window.fetch=request;
        renderMyPageSummary(); applyProfileHeader(); applyProfileDefaults();
      }
    });
    assert.equal(saveResult.cash,25000);
    assert.match(saveResult.summary,/미설정.*가용자본/);
    assert.deepEqual(saveResult.types,[]);
    assert.equal(await page.locator('dialog button.dialog-close[aria-label="닫기"]').count(),10);
    await page.locator('#mp_capital').fill(initialCash);
    assert.equal(await page.locator('#mpExtra').getAttribute('open'),null);
    assert.equal(await page.locator('#mp_work').isVisible(),false);
    await page.locator('#mpExtra > summary').focus();
    await page.keyboard.press('Enter');
    assert.equal(await page.locator('#mp_work').isVisible(),true);
    assert.equal(await page.locator('#mp_chungyak').isVisible(),false);
    assert.equal(await page.locator('.mine-fields #mp_debt').isVisible(),true);
    await page.locator('#mpPresale > summary').click();
    assert.equal(await page.locator('#mp_chungyak').isVisible(),true);
    for(const width of [180,360,390]){
      await page.setViewportSize({width,height:800});
      const profileWidth=await page.evaluate(()=>document.documentElement.scrollWidth);
      assert(profileWidth<=width,`profile page overflows at ${width}px: ${profileWidth}`);
    }
    await page.setViewportSize({width:360,height:800});
    await page.goBack();
    await page.goBack();
    await page.goBack();
    await page.waitForFunction(()=>document.body.className==='tab-dashboard');
    await page.getByRole('button',{name:'지역 흐름',exact:true}).click();
    assert.equal(new URL(page.url()).hash,'#signal');
    assert.equal(await page.getByRole('button',{name:'지역 흐름',exact:true}).getAttribute('aria-current'),'page');
    assert.equal(await page.locator('#groupSubnav').isVisible(),true);
    assert.equal(await page.getByRole('button',{name:/가격·수급/}).count(),1);
    await page.evaluate(()=>{allSignals=[
      {region:'테스트구',region_id:'kb:1114000000',group:'서울'},
      {region:'옆구',region_id:'kb:1115000000',group:'서울'},
      {region:'인천 중구',region_id:'kb:2811000000',group:'인천'}]; selected='테스트구';});
    await page.getByRole('button',{name:/지역 가격 비교/}).click();
    assert.equal(new URL(page.url()).hash,'#undervalued');
    assert.equal(await page.getByRole('button',{name:/지역 가격 비교/}).getAttribute('class').then(c=>c.includes('on')),true);
    assert.equal(await page.locator('#view-undervalued #sigMap').count(),1);
    assert.equal(await page.locator('#view-signal #sigMap').count(),0);
    assert.match(await page.locator('#sigMapLegend').textContent(),/선택 지역/);
    assert.match(await page.locator('#sigMapLegend').textContent(),/적정가 판정은 아닙니다/);
    await page.locator('#rpcCards').getByText('8억원').waitFor();
    assert.equal(await page.evaluate(()=>{
      const controls=document.getElementById('rpcRegionA').closest('.rpc-controls');
      const cards=document.getElementById('rpcCards');
      const map=document.getElementById('sigMapWrap');
      return Boolean(controls.compareDocumentPosition(cards)&Node.DOCUMENT_POSITION_FOLLOWING)
        && Boolean(cards.compareDocumentPosition(map)&Node.DOCUMENT_POSITION_FOLLOWING);
    }),true,'area and price numbers must precede the reference map');
    assert.match(await page.locator('#rpcCards').textContent(),/서울 테스트구[\s\S]*8건.*2026-05~2026-10/);
    assert.match(await page.locator('#rpcStatus').textContent(), /이번 달은 신고 중/);
    assert.equal(await page.locator('#rpcRegionA option[value="kb:2811000000"]').textContent(),'인천 중구');
    await page.locator('#rpcRegionB').selectOption('kb:1115000000');
    await page.locator('#rpcCards').getByText('7억원').waitFor();
    assert.match(await page.locator('#rpcCompare').textContent(),/중앙값 차이 1억원.*저평가됐다는 뜻은 아닙니다/);
    await page.locator('#rpcCompare').getByText(/조건을 맞춘 84㎡형.*2개 공통 구간/).waitFor();
    await page.locator('#rpcArea [value="59"]').click();
    assert.equal(await page.locator('#rpcArea [aria-pressed=true]').getAttribute('value'),'59');
    await page.locator('#rpcCards').getByText('중앙값 보류').first().waitFor();
    assert.equal(await page.locator('#rpcCards .rpc-median').count(),2);
    assert.match(await page.locator('#rpcCompare').textContent(),/표본 부족/);
    for(const width of [180,360,390,1280]){
      await page.setViewportSize({width,height:800});
      const layout=await page.evaluate(()=>({document:document.documentElement.scrollWidth,
        viewport:innerWidth,cards:document.getElementById('rpcCards').scrollWidth,
        available:document.getElementById('rpcCards').clientWidth}));
      assert(layout.document<=layout.viewport && layout.cards<=layout.available,
        `region price comparison overflow ${width}: ${JSON.stringify(layout)}`);
    }
    await page.setViewportSize({width:360,height:800});
    await page.getByRole('button',{name:/가격·수급/}).click();
    assert.equal(new URL(page.url()).hash,'#signal');
    await page.evaluate(()=>{window.__originalPlotPins=plotPins;window.__realSplit=mapSplit;mapSplit=()=>{};});
    await page.getByRole('button',{name:'매물 찾기',exact:true}).click();
    assert.equal(new URL(page.url()).hash,'#all');
    assert.equal(await page.getByRole('button',{name:'매물 찾기',exact:true}).getAttribute('aria-current'),'page');
    assert.equal(await page.getByRole('button',{name:'지역 흐름',exact:true}).getAttribute('aria-current'),null);
    assert.equal(await page.locator('#groupSubnav').isVisible(),false);
    const navWidth=await page.evaluate(()=>document.documentElement.scrollWidth);
    assert(navWidth<=360,`browse navigation overflows mobile viewport: ${navWidth}`);
    await page.evaluate(()=>{saleDistrict=null; _focusRegion='<img src=x onerror=alert(1)>'; renderListingFocus();});
    assert.equal(await page.locator('#listingFocus img').count(),0);
    assert.equal(await page.locator('#listingFocus').getByRole('button',{name:/전체 보기/}).count(),1);
    await page.locator('#listingFocus').getByRole('button',{name:/전체 보기/}).click();
    await page.getByText('일반·급매 매물은 지정된 개인 계정에서만 보입니다.',{exact:false}).waitFor();
    assert.match(await page.locator('#laStatus').textContent(),/지정된 개인 계정만/);
    assert.equal(await page.locator('#laResults').isVisible(),false);
    assert.doesNotMatch(await page.locator('#laList').textContent(),/위치를 확인/);
    await page.locator('#laEmpty button').click();
    await page.locator('#cxFindDlg[open]').waitFor();
    await page.keyboard.press('Escape');
    await page.evaluate(()=>switchTab('watch'));
    assert.equal(await page.locator('#hcSale').isVisible(),false);
    assert.equal(await page.locator('.hc-actions .primary:visible').textContent(),'단지 찾기');
    await page.locator('#hcComplex').click();
    await page.locator('#cxFindDlg[open]').waitFor();
    await page.keyboard.press('Escape');
    await page.evaluate(()=>switchTab('all'));
    // The large inventory should be fetched only when the owner's source files changed.
    const priorInventory=calls.filter(path=>path==='/api/listings/all').length;
    let observedVersion='version-1';
    await page.route('**/api/listings/sale-version',route=>route.fulfill({json:{version:observedVersion}}));
    await page.evaluate(()=>{
      const types=[..._laSel].join(',');
      const data={listings:[],meta:{private_access:true,sale_version:'version-1',
        general_scope:{fresh_count:12,successful_regions:1}}};
      _laCache.set(types,{at:Date.now(),data});
      _laApplyResponse(types,data);
      _laSel=new Set(['경매']);
      switchTab('watch');
    });
    await page.locator('#hcSale').click();
    assert.equal(await page.evaluate(()=>[..._laSel].join(',')), '일반매물,급매,찐매물');
    assert.equal(await page.locator('#laTypeChips').getByRole('button',{name:'매매',exact:true}).getAttribute('aria-pressed'),'true');
    await page.evaluate(()=>checkVisibleSaleVersion());
    assert.equal(calls.filter(path=>path==='/api/listings/all').length,priorInventory);
    observedVersion='version-2';
    await page.evaluate(()=>checkVisibleSaleVersion());
    await page.waitForFunction(()=>!_laRevalidating.size && _laAccessDenied);
    assert.equal(calls.filter(path=>path==='/api/listings/all').length,priorInventory+1);
    assert.equal(await page.locator('#laSourceScope').isVisible(),false);
    // Same source version, but the supplier refresh/price age boundary has passed.
    await page.evaluate(()=>{
      const types=[..._laSel].join(',');
      _laCache.set(types,{at:Date.now(),data:{listings:[],meta:{private_access:true,
        sale_version:'version-2',sale_expires_at:Date.now()/1000-1}}});
      return checkVisibleSaleVersion();
    });
    await page.waitForFunction(()=>!_laRevalidating.size);
    assert.equal(calls.filter(path=>path==='/api/listings/all').length,priorInventory+2);
    await page.unroute('**/api/listings/sale-version');
    let transientReads=0;
    await page.route('**/api/listings/all?*',route=>{
      transientReads++;
      return transientReads<=2?route.fulfill({status:502,body:'temporary gateway failure'})
        :route.fulfill({json:{listings:[],asof:'2026-09-21',meta:{private_access:false}}});
    });
    await page.evaluate(async()=>{_laCache.clear();await Promise.all([loadAllListings(),loadAllListings()]);});
    assert.equal(transientReads,3);
    assert.match(await page.locator('#laStatus').textContent(),/필터 결과 0건/);
    assert.doesNotMatch(await page.locator('#laEmpty').textContent(),/불러오지 못했어요/);
    await page.unroute('**/api/listings/all?*');
    const mapRequests=[];
    await page.route('**/api/listings/all?*',route=>{
      const params=new URL(route.request().url()).searchParams;
      mapRequests.push([params.get('compact'),params.getAll('region').map(v=>JSON.parse(v)),params.get('area')]);
      return route.fulfill({json:{listings:[],meta:{private_access:true,scoped:params.has('region'),
        available_regions:[{sido:'서울',region:'중구'},{sido:'인천',region:'중구'}]}}});
    });
    await page.evaluate(async()=>{
      _laCache.clear(); _laSel=new Set(_SALE_TYPES);
      setDistrictSearch({region:'중구',group:'서울',region_id:'kb:1114000000'},59);
      await Promise.all([loadAllListings(),loadAllListings()]);
      saleArea=saleDistrict=null;
      _mtRegionChoice.laMtFilter=[JSON.stringify(['인천','중구'])];
      await loadAllListings();
      _mtRegionChoice.laMtFilter=[];
      await loadAllListings();
      _laCache.clear();
    });
    assert.deepEqual(mapRequests,[['1',[['서울','중구'],['','중구']],'59'],['1',[['인천','중구']],null],['1',[],null]]);
    // The URL can be identical across a session/profile change. Only reuse
    // overlapping reads inside the same cache epoch.
    await page.evaluate(async()=>{
      const old=loadAllListings();
      _laInvalidateCache();
      await Promise.all([old,loadAllListings(),loadAllListings()]);
      _laCache.clear();
    });
    assert.equal(mapRequests.length,5);
    assert.equal(await page.evaluate(()=>_laPendingRead===null),true);
    await page.evaluate(()=>{
      const before=allSignals, old=selected;
      allSignals=[{region:'성남시',group:'경기',region_id:'kb:4113000000'},
        {region:'성남시 수정구',group:'경기',region_id:'kb:4113100000'}];
      selected='성남시 수정구';
      document.getElementById('toListingsBtn').click();
      allSignals=before;selected=old;
    });
    await page.waitForFunction(()=>!_laLoadingScope);
    assert.deepEqual(mapRequests.at(-1),['1',[['경기','성남시 수정구'],['','성남시 수정구']],null]);
    assert.match(await page.locator('#listingFocus').textContent(),/경기 성남시 수정구/);
    await page.evaluate(()=>{
      const before=allSignals, old=selected;
      allSignals=[{region:'성남시',group:'경기',region_id:'kb:4113000000'},
        {region:'성남시 수정구',group:'경기',region_id:'kb:4113100000'}];
      selected='성남시';
      document.getElementById('toListingsBtn').click();
      allSignals=before;selected=old;
    });
    await page.waitForFunction(()=>!_laLoadingScope);
    assert.deepEqual(mapRequests.at(-1),['1',[],null]);
    assert.equal(await page.evaluate(()=>inFocus('성남시 수정구')),true);
    await page.evaluate(()=>{_focusRegion=null; _laCache.clear();renderListingFocus();});
    await page.unroute('**/api/listings/all?*');
    await page.evaluate(()=>_laApplyResponse('일반매물',{
      listings:[],asof:'2026-09-28',meta:{private_access:true,general_refresh_failed:true}}));
    assert.equal(await page.locator('#laSourceWarning').isVisible(),true);
    assert.match(await page.locator('#laSourceWarning').textContent(),/현재 목록은 전체가 아니며/);
    await page.setViewportSize({width:180,height:800});
    assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),
      'source recovery notice must fit the narrow viewport');
    await page.setViewportSize({width:360,height:800});
    generalRefreshCooldown=true;
    await page.locator('#laGeneralRetry').click();
    await page.getByText(/10분이 지나야 다시 수집/).waitFor();
    assert.equal(await page.locator('#laSourceWarning').isVisible(),true);
    generalRefreshCooldown=false;
    await page.locator('#laGeneralRetry').click();
    await page.waitForFunction(()=>document.getElementById('laSourceWarning').style.display==='none');
    assert(calls.includes('/api/general-listings/refresh'));
    await page.evaluate(()=>_laApplyResponse('일반매물',{
      listings:[],asof:'2026-09-28',meta:{private_access:false,general_refresh_failed:true}}));
    assert.equal(await page.locator('#laSourceWarning').isVisible(),false,'guests must not see private refresh status');
    await page.evaluate(()=>_laApplyResponse('일반매물',{
      listings:[],asof:'2026-09-28',meta:{private_access:true,
        general_scope:{successful_regions:10,fresh_count:1700,failed_regions:1,page_limited_regions:2,complete_regions:8,page_size:90,max_pages:12}}}));
    assert.equal(await page.locator('#laSourceWarning').isVisible(),false);
    assert.match(await page.locator('#laSourceScope').textContent(),/한방 10곳에서 1,700건 확인 · 1곳 조회 실패 · 2곳 페이지 제한/);
    assert.match(await page.locator('#laSourceScope').textContent(),/8곳 끝까지 조회.*지역당 최대 1,080건/);
    await page.evaluate(()=>_laApplyResponse('일반매물',{
      listings:[],asof:'2026-09-28',meta:{private_access:true,
        general_scope:{successful_regions:29,fresh_count:9000,buy_only_regions:17,buy_max_pages:2,
          page_limited_regions:21,page_size:90,max_pages:12}}}));
    const expandedScope=await page.locator('#laSourceScope').textContent();
    assert.match(expandedScope,/한방 29곳에서 9,000건 확인.*매수 지역 추가 17곳.*최대 180건/);
    assert.doesNotMatch(expandedScope,/1,080건/);
    await page.evaluate(()=>_laApplyResponse('일반매물',{
      listings:[],asof:'2026-09-28',meta:{private_access:true,
        general_scope:{successful_regions:29,complete_regions:29,fresh_count:13000,buy_only_regions:17,
          buy_max_pages:12,page_limited_regions:0,zero_price_excluded:2,page_size:90,max_pages:12}}}));
    const fullScope=await page.locator('#laSourceScope').textContent();
    assert.match(fullScope,/13,000건 확인.*호가 0원 광고 2건 제외.*29곳 끝까지 조회.*매수 지역 추가 17곳/);
    assert.doesNotMatch(fullScope,/180건|일부 수집|페이지 제한|재시도/);
    assert.equal(await page.locator('#laSourceScope').isVisible(),true);
    assert(await page.locator('#laSourceScope').evaluate(el=>parseFloat(getComputedStyle(el).fontSize)>=13),
      'partial collection notice must not be tiny body text');
    await page.setViewportSize({width:180,height:800});
    assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),
      'partial collection notice must fit the narrow viewport');
    await page.setViewportSize({width:360,height:800});
    await page.evaluate(()=>_laApplyResponse('일반매물',{
      listings:[],asof:'2026-09-28',meta:{private_access:false,
        general_scope:{failed_regions:1,page_limited_regions:2}}}));
    assert.equal(await page.locator('#laSourceScope').isVisible(),false,'guests must not see private coverage');
    // Repeat the actual home → list → report → comparison path with a warm cache.
    await page.evaluate(()=>{
      const base={유형:'일반매물',단지명:'한방테스트단지',지역:'테스트구',시도:'서울',지역코드:'11140',총액:50000};
      const listings=[4,12,18].map(floor=>({...base,key:'일반매물:floor-'+floor,
        ref:{전용면적:floor===18?84.79:59,층:floor,hanbang_complex_id:'test'}}));
      listings[1].ad_label='광고 1 · 26.12.17 등록';
      listings.push({...listings[1],key:'일반매물:same-12',ad_label:'광고 2 · 26.11.13 등록'});
      _laCache.set(_SALE_TYPES.join(','),{at:Date.now(),data:{listings,meta:{private_access:true}}});
      _laSel=new Set(['경매']); _laSaleFilter='urgent';
      _mtRegionChoice.laMtFilter=[JSON.stringify(['서울','옆구'])];
      window.__splitBeforeJourney=mapSplit;
      mapSplit=window.__realSplit;
      brief.scope='서울'; brief.selected=null;
    });
    await page.locator('.tabs [data-group="home"]').click();
    await district.click();
    await page.locator('#districtDetail [data-area="59"]').click();
    await page.locator('#districtWhy').click();
    await page.locator('#toListingsBtn').filter({hasText:'59㎡ 매물'}).click();
    assert.deepEqual(await page.locator('#laTypeChips [aria-pressed=true]').allTextContents(),['매매']);
    assert.equal(await page.locator('#laMtFilter .mt-region-summary').textContent(),'서울 테스트구');
    assert.match(await page.locator('#listingFocus').textContent(),/59㎡ ±5㎡/);
    assert.equal(await page.locator('#laUrgentQuick').getAttribute('aria-pressed'),'false');
    assert.equal(await page.locator('#laList .ms-group-body .ms-row').count(),0);
    await page.setViewportSize({width:1366,height:860});
    await page.locator('#laList .ms-group-head').click();
    await page.waitForFunction(()=>document.documentElement.scrollHeight<=innerHeight+1,undefined,{timeout:4000});
    const offers=page.locator('#laList .ms-row:visible');
    assert.equal(await offers.count(),3);
    assert.match(await page.locator('#laList .ms-group-head').textContent(),/단지 내 광고 3건.*동일 호실 미확인/);
    await page.setViewportSize({width:360,height:640});
    await offers.filter({hasText:/12층.*광고 1/}).click();
    const revealedReport=page.locator('#laList .ms-detail:visible [data-report-key]');
    assert(await revealedReport.evaluate(el=>{
      const box=el.getBoundingClientRect(), list=el.closest('.ms-list').getBoundingClientRect();
      return box.top>=Math.max(0,list.top)&&box.bottom<=Math.min(innerHeight,list.bottom);
    }),'expanding a sale must reveal the report action without another swipe');
    const quotesBeforeReport=quotePayloads.length;
    await page.evaluate(()=>{
      const st=_ms.laMap;
      window.__beforeMap={st,L:window.L,route:window.showV2StationRoute};
      window.showV2StationRoute=(_,focus)=>{if(focus)window.__routeHeight=document.getElementById('laMap').offsetHeight;return true;};
      const selected=st.items.findIndex(row=>row.key==='일반매물:floor-12');
      document.getElementById('laResults').classList.remove('list-only');
      window.L={circleMarker:()=>({addTo(){return this;},remove(){}})};
      _ms.laMap={...st,unavailable:false,coords:{[selected]:[37.62,127.07]},
        map:{invalidateSize(){},closePopup(){},setView(p){this.center=p;}}};
    });
    assert(!await page.locator('#laMap').isVisible());
    await page.locator('#laMap').evaluate(map=>{
      const icon=document.createElement('div');
      icon.className='leaflet-marker-icon la-point';
      icon.textContent='다른 매물';
      map.append(icon);
    });
    await revealedReport.click();
    await page.locator('#v2MapSpace').waitFor();
    assert(!await page.locator('#laMap .la-point').isVisible());
    await page.locator('#laMap .la-point').evaluate(el=>el.remove());
    assert.match(await page.locator('#lrBudget').innerText(),/매물 소재지 기준/);
    assert.deepEqual(await page.evaluate(()=>_ms.laMap.map.center),[37.62,127.07]);
    // Leaflet positions tooltips in a zero-width, absolutely positioned pane.
    await page.locator('#laMap').evaluate(map=>{
      const pane=document.createElement('div');
      pane.className='leaflet-tooltip-pane';
      pane.style.cssText='position:absolute;width:0;height:0';
      const label=document.createElement('div');
      label.className='leaflet-tooltip station-label';
      label.style.cssText='position:absolute;padding:6px';
      label.textContent='테스트역 1호선 · 도보 약 35분 · 경로 2269m';
      pane.append(label);
      map.append(pane);
    });
    for(const width of [360,650]){
      await page.setViewportSize({width,height:800});
      const label=await page.locator('#laMap .station-label').boundingBox();
      assert(label.width>=120 && label.width<width/2 && label.height<=90,JSON.stringify(label));
      for(const expanded of [true,false]){
        await page.locator('#v2MapSpace').click();
        assert.equal(await page.locator('#v2MapSpace').getAttribute('aria-pressed'),String(expanded));
        const [map,panel]=await Promise.all(['#laMap','#v2ReportDlg'].map(sel=>page.locator(sel).boundingBox()));
        assert(Math.abs(map.y)<1 && Math.abs(map.width-width)<1 && Math.abs(map.height-panel.y)<2);
        assert.equal(map.height>400,expanded);
      }
    }
    await page.locator('#laMap .leaflet-tooltip-pane').evaluate(el=>el.remove());
    await page.setViewportSize({width:360,height:800});
    await page.locator('#v2ListingLocation').click();
    await page.locator('#v2ShowStationMap').click();
    assert.equal(await page.evaluate(()=>window.__routeHeight),416);
    assert.equal(await page.locator('#v2MapSpace').getAttribute('aria-pressed'),'true');
    await page.evaluate(()=>{
      window.showV2StationRoute=window.__beforeMap.route;
      _ms.laMap=window.__beforeMap.st;window.L=window.__beforeMap.L;
      document.getElementById('laResults').classList.toggle('list-only',!!_ms.laMap.unavailable);
      delete window.__beforeMap;
    });
    await page.locator('#v2Funds').click();
    await page.locator('#hcResult table').first().waitFor();
    assert.match(await page.locator('#hcHomes').textContent(),/5억원.*전용 59㎡ · 12층/);
    assert.equal(homeInputs.at(-1).homes[0].price,50000);
    assert.match(await page.locator('#hcHomes').textContent(),/실거래 기반 추정가.*9.1% 낮음.*5건/);
    assert.deepEqual(await page.locator('#hcHomes .hc-evidence span').allTextContents(),
      ['실거래 기반 추정가 5억 5,000만원','호가가 9.1% 낮음','5건','2026-05 ~ 2026-09']);
    assert.equal(await page.evaluate(()=>window.scrollY),0);
    assert(!await page.locator('#laMap').isVisible());
    await page.locator('#hcSale').click();
    assert.match(await page.locator('#listingFocus').textContent(),/서울 테스트구.*59㎡/);
    assert.equal(await page.evaluate(()=>_ms.laMap.items.length),3);
    const openAd=async n=>{
      const head=page.locator('#laList .ms-group-head');
      if(await head.getAttribute('aria-expanded')==='false')await head.click();
      const ad=offers.filter({hasText:'광고 '+n});
      if(await ad.getAttribute('aria-expanded')!=='true')await ad.click();
      await revealedReport.click();
      await page.locator('#v2ReportBody .lr-updated').filter({hasText:'광고 '+n}).waitFor();
      await page.locator('#v2Funds').click();
    };
    await openAd(1);
    await page.locator('#v2FundsStatus').filter({hasText:'이미 담은 광고입니다.'}).waitFor();
    await page.locator('#v2ReportDlg').getByRole('button',{name:'리포트 닫기'}).click();
    await openAd(2);
    await page.locator('#hcResult table').first().waitFor();
    assert.match(await page.locator('#hcResult thead').first().textContent(),/광고 1.*광고 2/);
    assert.deepEqual(homeInputs.at(-1).homes.map(h=>h.price),[50000,50000]);
    assert.match(await page.locator('#hcHomes').textContent(),/같은 이름의 단지 구분 필요/);
    assert.equal(quotePayloads.length,quotesBeforeReport,'report evidence must survive without name-only matching');
    assert(!/token-|reportEvidence|실거래 기반 추정가/.test(JSON.stringify(homeInputs.at(-1))));
    assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
    await page.locator('#hcSale').click();
    await page.locator('#listingFocus').getByRole('button',{name:'매매 면적 필터 해제'}).click();
    assert.equal(await page.evaluate(()=>_ms.laMap.items.length),4);
    assert.match(await page.locator('#listingFocus').textContent(),/서울 테스트구/);
    await page.locator('.tabs [data-group="home"]').click();
    await page.locator('#districtDetail [data-area="84"]').click();
    await page.locator('#districtListings').click();
    await offers.filter({hasText:/84.79㎡.*18층/}).waitFor();
    assert.equal(await offers.count(),1);
    await page.locator('#listingFocus').getByRole('button',{name:/전체 보기/}).click();
    await page.evaluate(()=>{
      manualHomes.length=0; renderHomeComparison();
      mapSplit=window.__splitBeforeJourney; delete _ms.laMap;
      _laCache.clear(); document.getElementById('laResults').classList.remove('list-only');
    });
    // Blocked map library and an exception during initialization must both
    // leave the real listing renderer and keyboard-operated detail usable.
    for(const width of [360,1280]){
      await page.setViewportSize({width,height:800});
      await page.evaluate(width=>{
        window.L=width===360?undefined:{map(){throw Error('map unavailable');}};
        document.getElementById('laResults').classList.add('show-map');
        const stub=mapSplit;
        try{
          mapSplit=window.__realSplit;
          _laApplyResponse('일반매물',{listings:[{key:'일반매물:fallback',유형:'일반매물',
            단지명:'목록확인단지',지역:'테스트구',시도:'서울',총액:50000}],
            asof:'2026-09-28',meta:{private_access:true}});
        }finally{mapSplit=stub;}
      },width);
      assert.equal(await page.locator('#laList .ms-row').count(),1);
      assert.equal(await page.locator('#laMapSwitch').isVisible(),false);
      assert.match(await page.locator('#laList [role=status]').textContent(),/지도.*목록/);
      const row=page.locator('#laList .ms-row');
      await row.press('Enter');
      assert.equal(await page.locator('#laList .ms-detail').getByText('매물 리포트 보기').isVisible(),true);
      await row.press('Space');
      assert.equal(await row.getAttribute('aria-expanded'),'false');
    }
    await page.evaluate(()=>{
      delete window.L;delete _ms.laMap;
      document.getElementById('laResults').classList.remove('list-only');
      document.getElementById('laList').replaceChildren();
    });
    await page.setViewportSize({width:360,height:800});
    const budgetUi=await page.evaluate(()=>{
      mapSplit=(_list,_map,items,opt)=>{window.__budgetItems=items;window.__budgetOpt=opt;};
      const row={key:'일반매물:budget',유형:'일반매물',단지명:'예산테스트단지',지역:'테스트구',
        시도:'서울',총액:50000,기회도:50,지표라벨:'등록일',지표값:'2026-10-03',
        lines:{cash:'계산상 됩니다',price:'호가',unknown:'확인 필요',next:'확인'}};
      _laApplyResponse('일반매물',{listings:[{...row,budget_fit:{status:'unknown',reason:'가정 변경'}}],
        asof:'2026-09-28',meta:{confirmed_budget:false,private_access:true}});
      const held={note:document.getElementById('laBudgetNote').textContent,
        sort:document.querySelector('#laSort option[value="budget"]').textContent,
        label:window.__budgetOpt.detail(window.__budgetItems[0]),
        cash:_buyerFour(window.__budgetItems[0],_eok).cash};
      _laApplyResponse('일반매물',{listings:[
        {...row,key:'above',총액:60000,budget_fit:{status:'above'}},
        {...row,key:'within',총액:40000,budget_fit:{status:'within'}},
        {...row,key:'unknown',총액:30000,budget_fit:{status:'unknown',reason:'지역 확인 필요'}}],
        asof:'2026-09-28',meta:{confirmed_budget:true,private_access:true}});
      return {held,order:window.__budgetItems.map(x=>x.key),
        within:window.__budgetOpt.detail(window.__budgetItems[0]),
        above:window.__budgetOpt.detail(window.__budgetItems[2]),
        cash:_buyerFour(window.__budgetItems[2],_eok).cash};
    });
    assert.match(budgetUi.held.note,/내 예산과 비교하려면 매수력을 확인해 주세요/);
    assert.match(budgetUi.held.sort,/예산 미확정/);
    assert.match(budgetUi.held.label,/매물 리포트 보기/);
    assert.doesNotMatch(budgetUi.held.cash,/계산상 됩니다/);
    assert.deepEqual(budgetUi.order,['within','unknown','above']);
    assert.match(budgetUi.within,/호가가 확정 상한 이내/);
    assert.match(budgetUi.above,/호가가 확정 상한 초과/);
    assert.match(budgetUi.cash,/상한보다 높습니다/);
    const priceUi=await page.evaluate(()=>{
      const base={유형:'일반매물',단지명:'가격테스트',지역:'테스트구',시도:'서울',기회도:10};
      _laApplyResponse('일반매물',{listings:[
        {...base,key:'high',총액:160000}, {...base,key:'unknown',총액:null},
        {...base,key:'low',총액:40000}],asof:'2026-09-28',
        meta:{confirmed_budget:false,private_access:true}});
      const all=window.__budgetItems.map(x=>x.key);
      document.getElementById('laPriceMax').value='150000'; onLaPrice();
      const filtered=window.__budgetItems.map(x=>x.key);
      const note=document.getElementById('laPriceNote').textContent;
      resetLaPrice();
      return {all,filtered,restored:window.__budgetItems.map(x=>x.key),note};
    });
    assert.deepEqual(priceUi.all,['low','high','unknown']);
    assert.deepEqual(priceUi.filtered,['low']);
    assert.deepEqual(priceUi.restored,priceUi.all);
    assert.match(priceUi.note,/가격 미상 1건 제외/);
    await page.evaluate(()=>{
      _laPriceChoices.clear(); _laSel=new Set(_SALE_TYPES); toggleLaMore(false);
      const base={유형:'일반매물',단지명:'예산범위',지역:'테스트구',시도:'서울',기회도:10};
      window.__budgetRangeData={listings:[62999,63000,77000,77001,null].map((price,i)=>({...base,key:String(i),총액:price})),
        asof:'2026-10-05',meta:{confirmed_budget:true,budget_manwon:70000,private_access:true}};
      _laApplyResponse(_SALE_TYPES.join(','),window.__budgetRangeData);
    });
    assert.deepEqual(await page.evaluate(()=>window.__budgetItems.map(x=>x.key)),['1','2']);
    assert.equal(await page.locator('#laMoreFilters').isVisible(),false);
    assert.equal(await page.locator('#laPriceQuick').isVisible(),true);
    assert.equal(await page.locator('#laPriceKind').textContent(),'매매 예산 ±10%');
    assert.equal(await page.locator('#laPriceRange').textContent(),'6억\u00a03,000만원 ~ 7억\u00a07,000만원');
    for(const width of [180,360,620,1280]){
      await page.setViewportSize({width,height:800});
      assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),`budget chip must fit ${width}px`);
      if(width>=360)assert(await page.locator('#laPriceRange').evaluate(el=>{
        const line=document.createRange(); line.selectNodeContents(el);
        return line.getClientRects().length===1;
      }),'keep both budget endpoints together at mobile width');
    }
    await page.setViewportSize({width:360,height:800});
    await page.locator('#laPriceQuick').getByRole('button',{name:'가격 필터 해제',exact:true}).click();
    await page.evaluate(()=>_laApplyResponse(_SALE_TYPES.join(','),window.__budgetRangeData));
    assert.equal(await page.evaluate(()=>window.__budgetItems.length),5,'cleared price filter survives refresh');
    await page.locator('#laMoreBtn').click();
    await page.locator('#laBudgetReset').click();
    assert.equal(await page.evaluate(()=>window.__budgetItems.length),2);
    assert.match(await page.locator('#laStatus').textContent(),/^필터 결과 2건 · 지역 신호 기준 2026-10-05$/);
    await page.evaluate(()=>{
      const base=window.__budgetRangeData.listings[0];
      const listings=[{...base,key:'a',총액:110000},{...base,key:'b',총액:120000}];
      _laApplyResponse(_SALE_TYPES.join(','),{...window.__budgetRangeData,listings});
    });
    assert.match(await page.locator('#laStatus').textContent(),/^필터 결과 0건/);
    assert.match(await page.locator('#laEmpty').textContent(),/예산 ±10%/);
    await page.getByRole('button',{name:'가격 제한 없이 2건 보기'}).click();
    assert.deepEqual(await page.evaluate(()=>window.__budgetItems.map(x=>x.key)),['a','b']);
    assert.match(await page.locator('#laStatus').textContent(),/^필터 결과 2건/);
    await page.evaluate(()=>{_laApplyResponse(_SALE_TYPES.join(','),window.__budgetRangeData); resetLaBudget();});
    assert.equal(await page.locator('#laPriceMin').inputValue(),'63000');
    assert.equal(await page.locator('#laPriceMax').inputValue(),'77000');
    assert.equal(await page.locator('#laPriceMin').getAttribute('aria-valuetext'),'6억\u00a03,000만원');
    const overlaps=await page.evaluate(()=>{
      const a=document.getElementById('laPriceMin').getBoundingClientRect(),b=document.getElementById('laPriceMax').getBoundingClientRect();
      return a.left<b.right && b.left<a.right && a.top<b.bottom && b.top<a.bottom;
    });
    assert.equal(overlaps,false,'each price limit needs its own pointer target');
    await page.evaluate(()=>{_laPriceChoices.clear(); toggleLaMore(false);});
    const priceEvidenceUi=await page.evaluate(()=>{
      const base={유형:'일반매물',지역:'테스트구',시도:'서울',총액:50000,기회도:10,지역식별상태:'matched',
        ref:{전용면적:59,hanbang_id:'sample',hanbang_complex_id:'complex'},source:'hanbang'};
      _laApplyResponse('일반매물',{listings:[
        {...base,key:'single',단지명:'단일근거',price_comparison:{상태:'관측비교',호가차이율:-12,표본수:4}},
        {...base,key:'overlap',단지명:'근거중첩',price_comparison:{상태:'관측비교',호가차이율:-5,표본수:4},
          asking_comparison:{상태:'관측비교',호가차이율:-7,표본수:3,공급사:'hanbang'},
          price_reduction:{상태:'수집호가인하관측',차이율:-2,관측횟수:2,확인시각:100}},
        {...base,key:'positive',단지명:'양의비교',price_comparison:{상태:'관측비교',호가차이율:3,표본수:5}}
      ],asof:'2026-09-28',meta:{confirmed_budget:false,private_access:true}});
      document.getElementById('laSort').value='evidence_overlap'; onLaSort();
      return {order:window.__budgetItems.map(x=>x.key),detail:window.__budgetOpt.detail(window.__budgetItems[0])};
    });
    assert.equal(priceEvidenceUi.order[0],'overlap');
    assert.doesNotMatch(priceEvidenceUi.detail,/여러 가격 근거 관측:/);
    assert.match(priceEvidenceUi.detail,/가격 근거/);
    assert.match(priceEvidenceUi.detail,/같은 전용면적 실거래 중앙값 대비 5% 낮음/);
    assert.doesNotMatch(priceEvidenceUi.detail,/선택한 매물 확인/);
    const ambiguousFavorite=await page.evaluate(async()=>{
      const originalFetch=window.fetch, oldFavorites=_favs, oldIdentity=_favComplexIdentity;
      _favs=new Set(['complex:중구|옛 관심단지']);
      _favComplexIdentity=new Map([['중구|옛 관심단지',{status:'needs_reselection',
        message:'이름만 저장된 중구는 서울·개편 전 인천을 구별할 수 없습니다.'}]]);
      window.fetch=(input,...args)=>String(input)==='/api/complex-watch'
        ? Promise.resolve({ok:true,json:async()=>({ready:true,total:1,moved_total:0,quiet:true,items:[],
            unavailable:[{key:'중구|옛 관심단지','단지명':'옛 관심단지','지역':'중구',
              reason:'이름만 저장된 중구는 서울·개편 전 인천을 구별할 수 없습니다. 지역 재선택 전 변화 판정을 보류합니다.'}]})})
        : originalFetch(input,...args);
      try {
        await renderFavList(); await _loadComplexWatch();
        return {favorite:document.getElementById('favListBody').innerHTML,
          complexWatch:document.getElementById('dashCxWrap').innerHTML};
      }
      finally { window.fetch=originalFetch; _favs=oldFavorites; _favComplexIdentity=oldIdentity; }
    });
    assert.match(ambiguousFavorite.favorite,/서울·개편 전 인천을 구별할 수 없습니다/);
    assert.match(ambiguousFavorite.favorite,/지역 재선택/);
    assert.doesNotMatch(ambiguousFavorite.favorite,/＋비교|>상세</);
    assert.match(ambiguousFavorite.complexWatch,/서울·개편 전 인천을 구별할 수 없습니다/);
    assert.match(ambiguousFavorite.complexWatch,/중구/);
    assert.doesNotMatch(ambiguousFavorite.complexWatch,/openComplex/);
    const manyUnavailable=await page.evaluate(async()=>{
      const originalFetch=window.fetch;
      window.fetch=(input,...args)=>String(input)==='/api/complex-watch'
        ? Promise.resolve({ok:true,json:async()=>({ready:true,total:5,moved_total:0,quiet:true,items:[],
            unavailable:[1,2,3,4,5].map(i=>({key:`지역|${i}단지`,'단지명':`${i}단지`,'지역':'지역',
              reason:'지역 재선택 전 변화 판정을 보류합니다.'}))})})
        : originalFetch(input,...args);
      try {
        await _loadComplexWatch();
        const wrap=document.getElementById('dashCxWrap');
        const details=wrap.querySelector('.dash-unavailable details');
        return {html:wrap.innerHTML,topRows:wrap.querySelectorAll('.dash-unavailable > div:nth-child(n+2)').length,
          foldedRows:details?.querySelectorAll('.dash-more-body > div').length||0,folded:details?.open===false};
      } finally { window.fetch=originalFetch; }
    });
    assert.doesNotMatch(manyUnavailable.html,/관심단지의 최근 변화가 없습니다|실거래 조회/);
    assert.match(manyUnavailable.html,/확인이 필요한 나머지 2곳 보기/);
    const staleFavorite=await page.evaluate(async()=>{
      const originalFetch=window.fetch, originalOpen=openComplex;
      const wrap=document.getElementById('dashCxWrap');
      let opened;
      window.fetch=async(input,...args)=>String(input)==='/api/complex-watch'
        ? {ok:true,json:async()=>({ready:true,quiet:true,items:[],total:4,
          unavailable:[1,2,3,4].map(i=>({key:'kb:1135000000|아파트'+i,'단지명':'아파트'+i,'지역':'노원구',
            reason:'최근 7일 내에 수집한 자료가 없습니다.',can_retry:i===4}))})}
        : originalFetch(input,...args);
      openComplex=(...args)=>{opened=args;};
      try {
        await _loadComplexWatch();
        const detail=wrap.querySelector('details');
        detail.open=true;
        wrap.querySelector('[data-watch-retry]').click();
        return {opened,buttons:wrap.querySelectorAll('[data-watch-retry]').length,text:wrap.textContent};
      } finally { window.fetch=originalFetch;openComplex=originalOpen; }
    });
    assert.equal(staleFavorite.buttons,1);
    assert.deepEqual(staleFavorite.opened,['아파트4','노원구',null,'kb:1135000000']);
    assert.doesNotMatch(staleFavorite.text,/변화가 없습니다/);
    assert.equal(manyUnavailable.topRows,3,'only the first three unavailable favorites are initially visible');
    assert.equal(manyUnavailable.foldedRows,2,'the remaining unavailable favorites are retained');
    assert.equal(manyUnavailable.folded,true,'remaining unavailable favorites are folded but retained');
    const reselected=await page.evaluate(async()=>{
      const originalFetch=window.fetch, originalToggle=toggleFav;
      let saved=null;
      window.fetch=(input,...args)=>String(input)==='/api/v2/discovery/regions'
        ? Promise.resolve({ok:true,json:async()=>({regions:[{code:'11140',name:'중구',label:'서울 · 중구'}]})})
        : originalFetch(input,...args);
      toggleFav=async(kind,key,label)=>{ saved={kind,key,label}; return true; };
      try{
        await toggleComplexFav('중구','옛 관심단지');
        const dlg=document.getElementById('complexRegionPickDlg');
        const options=document.getElementById('complexRegionPickOptions').textContent;
        dlg.querySelector('#complexRegionPickOptions button').click();
        await new Promise(resolve=>setTimeout(resolve,0));
        return {options,saved};
      }finally{
        document.getElementById('complexRegionPickDlg').close();
        window.fetch=originalFetch; toggleFav=originalToggle;
      }
    });
    assert.match(reselected.options,/서울 · 중구 · 이 단지가 맞습니다/);
    assert.deepEqual(reselected.saved,{kind:'complex',key:'kb:1114000000|옛 관심단지',label:'옛 관심단지'});
    await page.evaluate(()=>{window.__generalRows=[]; mapSplit=(listId,mapId,items,opt)=>{
      window.__generalRows=items; document.getElementById(listId).innerHTML=opt.summary(items[0]).nm+opt.detail(items[0]);
    }; switchTab('general');});
    await page.locator('#view-general').getByText('한방테스트단지').waitFor();
    assert(calls.includes('/api/general-listings'));
    assert.match(await page.locator('#hbStatus').textContent(),/전체 매물 아님/);
    assert.equal(await page.locator('#view-general .watch-btn').count(),1);
    await page.evaluate(()=>switchTab('watch'));
    await page.getByText('찜 당시보다 하락 1억원').waitFor();
    assert.equal(await page.locator('.watch-card-head .watch-btn').count(),0,
      'primary favorite card offers only the candidate action');
    assert.equal(await page.locator('.watch-card-more > summary').textContent(),'알림·찜 관리');
    assert.equal(await page.locator('.watch-records').getAttribute('open'),null);
    assert.equal(await page.locator('.watch-card-more').getAttribute('open'),null);
    assert.equal(await page.locator('.watch-card-prior').count(),0);
    assert.equal(await page.locator('.watch-card-detail-line').isVisible(),false);
    assert.equal(await page.locator('.watch-alternatives').isVisible(),false);
    assert.equal(await page.locator('#view-watch .watch-btn').isVisible(),false);
    await page.locator('.watch-card-more > summary').click();
    assert.match(await page.locator('.watch-card-detail-line').textContent(),/찜 당시 호가/);
    assert.match(await page.locator('.watch-alternatives').textContent(),/같은 단지의 다른 매물/);
    assert.match(await page.locator('#view-watch .watch-btn').textContent(),/찜 해제/);
    for(const width of [180,360,390,1280]){
      await page.setViewportSize({width,height:800});
      const watchWidth=await page.evaluate(()=>{const card=document.querySelector('.watch-card'),edge=card.getBoundingClientRect().right;
        return {page:document.documentElement.scrollWidth,card:card.scrollWidth,available:card.clientWidth,
          overflow:[...card.querySelectorAll('*')].filter(el=>el.getBoundingClientRect().right>edge+1)
            .slice(0,5).map(el=>`${el.tagName}.${el.className}: ${el.textContent.trim().slice(0,25)}`)};});
      assert(watchWidth.page<=width && watchWidth.card<=watchWidth.available,
        `watch page overflows at ${width}px: ${JSON.stringify(watchWidth)}`);
    }
    await page.setViewportSize({width:360,height:800});
    assert.equal(await page.locator('#view-watch .watch-btn').getAttribute('aria-pressed'),'true');
    await page.locator('#view-watch').getByRole('button',{name:'매물 확인'}).click();
    await page.locator('#v2ReportDlg').getByText('한방테스트단지',{exact:false}).waitFor();
    assert.equal(await page.locator('#v2BackToDiscovery').isVisible(),false);
    await page.locator('#v2ReportDlg').getByRole('button',{name:'리포트 닫기'}).click();
    await page.evaluate(()=>window.SignalV2.openListing('경매:auction-1'));
    await page.locator('#v2ReportBody').getByText('경매 물건, 먼저 확인할 두 가지',{exact:true}).waitFor();
    const auctionReportText=await page.locator('#v2ReportBody').textContent();
    assert.match(auctionReportText,/최저매각가/);
    assert.match(auctionReportText,/권리 안전성·필요 현금·입찰가/);
    assert.match(auctionReportText,/매각물건명세서·현황조사서·감정평가서/);
    assert.doesNotMatch(auctionReportText,/가격은 괜찮나요|내 예산에 맞나요|중개사에게 실제 호가 확인/);
    assert.match(auctionReportText,/사건·권리 정보 아님/);
    assert.match(auctionReportText,/경매 최저가·낙찰가와는 다른 자료/);
    assert.doesNotMatch(auctionReportText,/수집 호가와 가격 변화/);
    assert.equal(await page.locator('#v2ListingCompare').count(),0);
    assert.equal(await page.locator('#v2OpenCompare').count(),0);
    await page.locator('#v2ReportDlg').getByRole('button',{name:'내 입찰 상한 계산'}).click();
    await page.locator('#aucContext').getByText('목록 최저매각가').waitFor();
    await page.locator('#calcDlg').evaluate(el=>el.close());
    await page.evaluate(()=>switchTab('watch'));
    assert.equal(await page.locator('.watch-card-more').getAttribute('open'),'');
    await page.getByRole('spinbutton',{name:'목표 호가(만원)'}).fill('47000');
    await Promise.all([page.waitForResponse(r=>r.url().includes('/api/listing-watch/price-target') && r.request().method()==='PUT'),
      page.locator('#view-watch').getByRole('button',{name:'목표 저장·해제'}).click()]);
    assert.deepEqual(targetPayloads,[{key:'급매:synthetic-1',target_manwon:47000}]);
    assert.equal(await page.locator('.watch-card-more').getAttribute('open'),'');
    await page.getByRole('spinbutton',{name:'목표 호가(만원)'}).fill('');
    await Promise.all([page.waitForResponse(r=>r.url().includes('/api/listing-watch/price-target') && r.request().method()==='DELETE'),
      page.locator('#view-watch').getByRole('button',{name:'목표 저장·해제'}).click()]);
    assert.equal(watchTargets.size,0);
    await page.setViewportSize({width:180,height:800});
    const watchKinds=await page.evaluate(()=>{
      const saved=_watchItems;
      const sale=_watchItems[0];
      _watchItems=[sale,
        {...sale,key:'청약:watch-test',kind:'청약',name:'청약후보',current:{...sale.current,status:'접수예정',dday:4}},
        {...sale,key:'청약:past-test',kind:'청약',name:'지난청약',current:{...sale.current,status:'마감',dday:-1}},
        {...sale,key:'경매:watch-test',kind:'경매',name:'경매후보',current:{...sale.current,status:'매각예정',dday:7}}];
      renderListingWatch();
      const snapshot=()=>({status:document.getElementById('watchStatus').textContent,
        tabs:document.getElementById('watchKinds').textContent,
        rows:document.querySelectorAll('#watchList .watch-card').length,
        text:document.getElementById('watchList').textContent,
        columns:[...document.querySelectorAll('#watchList th')].map(el=>el.textContent),
        note:document.getElementById('watchSortNote').textContent,
        pageWidth:document.documentElement.scrollWidth,
        budgetDisabled:document.querySelector('#watchSort [value="budget"]').disabled});
      const result={sale:snapshot()};
      document.querySelector('#watchKinds [data-watch-kind="presale"]').click();
      result.presale=snapshot();
      document.querySelector('#watchKinds [data-watch-kind="auction"]').click();
      result.auction=snapshot();
      _watchKind='sale';
      _watchItems=[{...sale,current:{...sale.current,stale:false,source_conflict:false,
        budget_fit:{status:'within',gap_manwon:2000},
        price_comparison:{상태:'관측비교',호가차이율:-5,표본수:4,중앙값:53000}}}];
      renderListingWatch(); result.verified=snapshot();
      _watchItems=saved;_watchKind='sale';_watchKindChosen=false;renderListingWatch();
      return result;
    });
    assert.match(watchKinds.sale.status,/전체 4건 · 매매 1건/);
    assert.match(watchKinds.sale.tabs,/청약 2.*경매 1/);
    assert.doesNotMatch(watchKinds.sale.text,/추천 1순위|비교 우선 후보/);
    assert.match(watchKinds.sale.note,/근거가 충분한 후보가 없어/);
    assert.match(watchKinds.verified.text,/비교 우선 후보/);
    assert.match(watchKinds.verified.note,/지역 신호는 별개/);
    assert.equal(watchKinds.presale.rows,2);
    assert.equal(watchKinds.presale.columns.length,4);
    assert.match(watchKinds.presale.text,/청약후보.*청약 자격·공고문 확인 필요/s);
    assert(watchKinds.presale.text.indexOf('청약후보')<watchKinds.presale.text.indexOf('지난청약'));
    assert.doesNotMatch(watchKinds.presale.text,/매매 추천|경매후보/);
    assert.equal(watchKinds.presale.budgetDisabled,true);
    assert.match(watchKinds.auction.note,/입찰 추천이 아닙니다/);
    assert.equal(watchKinds.auction.columns.length,4);
    assert.match(watchKinds.auction.text,/경매후보.*사건문서·권리·점유 확인 필요/s);
    assert.doesNotMatch(watchKinds.auction.text,/매매 추천|청약후보/);
    assert([watchKinds.sale,watchKinds.presale,watchKinds.auction].every(view=>view.pageWidth<=180),
      `watch type views overflow at 180px: ${JSON.stringify(watchKinds)}`);
    await page.setViewportSize({width:360,height:800});
    const generalCalls=calls.filter(x=>x==='/api/general-listings').length;
    await page.evaluate(()=>{_ms.hbMap={map:{invalidateSize(){}}}; switchTab('general');});
    assert.equal(calls.filter(x=>x==='/api/general-listings').length,generalCalls);
    await page.evaluate(()=>switchTab('dashboard'));
    await page.evaluate(()=>openLoanCalc(50000,'합성 후보'));
    await page.getByText('확인 필요 · 가정 기반 추정, 은행 승인 전',{exact:true}).waitFor();
    assert.match(await page.locator('#loanOut').textContent(),/월 한도 115만원 · 금리 1%p 상승 시 5만원 초과/);
    await page.locator('#ln_rate').fill('4.00');
    await page.locator('#loanOut').getByText(/직접 입력 연 4.00%/).waitFor();
    assert(await page.locator('#loanDlg').evaluate(el=>el.scrollWidth<=el.clientWidth));
    await page.getByRole('button',{name:'대출 계산기 닫기'}).click();

    // Execute real row rendering and selection against the browser DOM.
    await page.evaluate(()=>{
      document.querySelectorAll('dialog[open]').forEach(d=>d.close());
      document.getElementById('dashBody').innerHTML='<div id="testList"></div>';
      window.__popup=[];
      _ms.test={listId:'testList',items:[{id:'A'},{id:'B'}],coords:{},markers:{},sel:null,
        map:{setView(){}},opt:{summary:x=>({nm:x.id}),detail:x=>`<button>확인 ${x.id}</button>`,geoq:x=>x.id}};
      // Map adapter only: chart vendors/network are outside this UI contract test.
      plotPins=()=>{ for(let i=0;i<2;i++) _ms.test.markers[i]={getElement:()=>null,getLatLng:()=>[37,127],openPopup:()=>window.__popup.push(i),closePopup(){}}; };
      renderMsList('test',[0,1]);
    });
    const a=page.locator('#testList .ms-row').nth(0),b=page.locator('#testList .ms-row').nth(1);
    await a.focus(); await page.keyboard.press('Enter');
    assert.equal(await a.getAttribute('aria-expanded'),'true');
    await page.keyboard.press('Space');
    assert.equal(await a.getAttribute('aria-expanded'),'false');
    await page.waitForTimeout(240);
    assert.deepEqual(await page.evaluate(()=>window.__popup),[]);
    await a.click(); await b.click();
    await page.waitForTimeout(240);
    assert.equal(await a.getAttribute('aria-expanded'),'false');
    assert.equal(await b.getAttribute('aria-expanded'),'true');
    assert.deepEqual(await page.evaluate(()=>window.__popup),[1]);
    await page.getByRole('button',{name:'확인 B',exact:true}).focus();
    await page.keyboard.press('Escape');
    assert.equal(await b.getAttribute('aria-expanded'),'false');
    assert.equal(await b.evaluate(el=>el===document.activeElement),true);
    await page.evaluate(()=>{
      _ms.test.items=Array.from({length:130},(_,i)=>({id:String(i)}));
      renderMsList('test',Array.from({length:130},(_,i)=>i));
    });
    assert.equal(await page.locator('#testList .ms-row').count(),60);
    await page.locator('#testList').getByRole('button',{name:/더 보기/}).click();
    assert.equal(await page.locator('#testList .ms-row').count(),120);
    await page.evaluate(()=>{
      const common={유형:'일반매물',지역코드:'11350',단지명:'한 단지',source:'hanbang',
        ref:{hanbang_complex_id:'c1'},평형:25};
      _ms.test.items=[{...common,id:'A'},{...common,id:'B'},
        {...common,id:'C',지역코드:'28110'}];
      _ms.test.opt={summary:x=>({nm:x.id}),detail:x=>`<button>확인 ${x.id}</button>`,
        groupKey:window.__budgetOpt.groupKey,groupLabel:window.__budgetOpt.groupLabel};
      _ms.test.listLimit=60; _ms.test.openGroupKeys=new Set();
      _ms.test.viewIndices=[0,1,2];
      const marker={getElement:()=>null,getLatLng:()=>[37,127],openPopup(){},closePopup(){}};
      _ms.test.markers={0:marker,1:marker,2:marker};
      renderMsList('test',[0,1,2]);
    });
    assert.equal(await page.locator('#testList .ms-group').count(),1);
    const groupHead=page.locator('#testList .ms-group-head');
    assert.match(await groupHead.textContent(),/2개 매물/);
    assert.equal(await groupHead.getAttribute('aria-expanded'),'false');
    await groupHead.click();
    const groupedRow=page.locator('#testList .ms-group .ms-row[data-i="1"]');
    await groupedRow.click();
    assert.equal(await groupedRow.getAttribute('aria-expanded'),'true');
    await groupedRow.click();
    assert.equal(await groupedRow.getAttribute('aria-expanded'),'false');
    await groupHead.click();
    assert.equal(await groupHead.getAttribute('aria-expanded'),'false');
    await page.evaluate(()=>selectMsRow('test',1));
    assert.equal(await groupHead.getAttribute('aria-expanded'),'true');
    assert.equal(await groupedRow.getAttribute('aria-expanded'),'true');
    await groupHead.click();
    assert.equal(await page.evaluate(()=>_ms.test.sel),null);
    await page.evaluate(async()=>{
      loadComplexAgents=()=>{}; loadCxTxCosts=()=>{};
      await openComplex('테스트단지','테스트구');
    });
    const buildingPath='/api/complex/테스트구/테스트단지/building';
    assert.equal(calls.filter(path=>decodeURIComponent(path)===buildingPath).length,0,'closed building details do not fetch');
    assert.equal(calls.includes('/api/loan-scenarios'),false,'complex view no longer loads legacy LTV scenarios');
    assert.equal(await page.locator('#cxLoanScen').count(),0);
    await page.locator('#cxMoreDetails > summary').click();
    await page.getByText('세대 123',{exact:true}).waitFor();
    assert.equal(calls.filter(path=>decodeURIComponent(path)===buildingPath).length,1);
    await page.locator('#cxMoreDetails > summary').click();
    await page.locator('#cxMoreDetails > summary').click();
    assert.equal(calls.filter(path=>decodeURIComponent(path)===buildingPath).length,1,'reopening does not refetch the same details');
    await page.getByText('내가 확인한 호가와 비교하기',{exact:true}).click();
    await page.locator('#cxQuoteFloor').fill('11');
    await page.locator('#cxQuoteAmount').fill('48000');
    await page.locator('#cxQuoteBtn').click();
    await page.getByText('산술 차이',{exact:false}).waitFor();
    assert.match(await page.locator('#cxQuoteResult').textContent(),/2,000만.*낮음/);
    assert.match(await page.locator('#cxQuoteResult').textContent(),/11층 ±2층/);
    await page.keyboard.press('Escape');
    buildingUnavailable=true;
    await page.evaluate(()=>openComplex('테스트단지','테스트구'));
    await page.locator('#cxMoreDetails > summary').click();
    await page.getByText('이 단지의 건축물대장을 연결하지 못했습니다.',{exact:false}).waitFor();
    assert.doesNotMatch(await page.locator('#cxBuilding').textContent(),/키 미설정|지번 매칭 실패/);
    assert.equal(await page.locator('#cxBuilding a').getAttribute('href'),
      'https://www.gov.kr/mw/AA020InfoCappView.do?CappBizCD=15000000098');
    await page.keyboard.press('Escape');
    await page.evaluate(()=>{
      document.body.insertAdjacentHTML('beforeend', '<div id="qsEvidenceFixture">'
        +qsEvidenceBtn({단지명:'테스트단지',지역:'테스트구',호가:48000,전용면적:84.9,층:11})+'</div>');
    });
    await page.locator('#qsEvidenceFixture .qs-evidence').click();
    await page.getByText('산술 차이',{exact:false}).waitFor();
    assert.equal(await page.locator('#cxQuoteDetails').getAttribute('open'),'');
    assert.equal(await page.locator('#cxQuoteArea').inputValue(),'84.9');
    assert.equal(await page.locator('#cxQuoteFloor').inputValue(),'11');
    assert.deepEqual(quotePayloads.at(-1),{asking:48000,exclusive_m2:84.9,floor:11});
    await page.keyboard.press('Escape');
    await page.evaluate(()=>{
      document.getElementById('qsEvidenceFixture').innerHTML=qsEvidenceBtn(
        {단지명:'테스트단지',지역:'테스트구',호가:48000,전용면적:59.9,층:11});
    });
    const callsBefore=quotePayloads.length;
    await page.locator('#qsEvidenceFixture .qs-evidence').click();
    await page.getByText('다른 면적의 거래로 대신 비교하지 않습니다.',{exact:false}).waitFor();
    assert.equal(quotePayloads.length,callsBefore);
    await page.keyboard.press('Escape');
    await page.evaluate(()=>document.body.insertAdjacentHTML('beforeend',
      '<div id="analysisFixture">'+reportBtn('일반매물:synthetic-hb-1')+'</div>'));
    await page.locator('#analysisFixture button').click();
    await page.locator('#v2ReportBody').getByText('한방테스트단지',{exact:false}).waitFor();
    assert(!await page.locator('#v2MapSpace').isVisible(),'no expansion button without a located listing');
    assert.match(await page.locator('#lrPrice').textContent(),/실거래 비교 근거[\s\S]*가격 비교에 필요한 거래가 부족해요/);
    assert.match(await page.locator('#lrBudget').textContent(),/내 예산에 맞나요[\s\S]*내 자금을 입력하고 비교/);
    assert.equal(await page.locator('#v2ReportBody .v2-report-more[open]').count(),0);
    assert.doesNotMatch(await page.locator('#v2ReportBody .v2-report-section').allTextContents().then(rows=>rows.join(' ')),/출입구가 검증되지|통학구역 자료를 연결하지/);
    const reportLayout=await page.evaluate(()=>({modal:document.getElementById('v2ReportDlg').matches(':modal'),
      width:document.getElementById('v2ReportDlg').getBoundingClientRect().width,
      top:document.getElementById('v2ReportDlg').getBoundingClientRect().top,viewport:innerHeight}));
    assert.equal(reportLayout.modal,false);
    assert(reportLayout.top>0 && reportLayout.width<=360 && reportLayout.top<reportLayout.viewport/2);
    const fieldLinks=await page.locator('#v2ReportBody .v2-field-link').evaluateAll(links=>links.map(link=>({
      text:link.textContent,href:link.href,target:link.target,rel:link.rel,referrer:link.referrerPolicy})));
    assert.equal(fieldLinks.length,4);
    assert(fieldLinks.every(link=>link.target==='_blank' && link.rel.includes('noopener') && link.referrer==='no-referrer'));
    assert(fieldLinks[0].href.startsWith('https://search.naver.com/search.naver?query='));
    assert(fieldLinks[1].href.startsWith('https://map.naver.com/p/search/'));
    assert(fieldLinks[2].href.startsWith('https://hogangnono.com/search?q='));
    assert.equal(fieldLinks[3].href,'https://www.asil.kr/asil/index.jsp');
    await page.locator('#v2ReportDlg').getByRole('button',{name:'리포트 닫기'}).click();
    // Unified sale controls and real list DOM; map tiles/network remain stubbed.
    await page.evaluate(async()=>{
      mapSplit=(listId,mapId,items,opt)=>{
        _ms[mapId]={items,opt,listId,listLimit:60,openGroupKeys:new Set(),markers:{},coords:{},map:{invalidateSize(){}}};
        renderMsList(mapId,items.map((_,i)=>i));
      };
      openTypedList('매매'); await loadAllListings();
      _watchKeys=new Set(['찐매물:merged-1']);
      _mtBuyOnly=false; _focusRegion=null; _mtGradeSet=new Set(['A','B','C','D','E']);
      const base={지역:'테스트구',시도:'서울',지역코드:'11140',지역식별상태:'matched',시그널:'HELD',총액:50000,기회도:0,
        price_comparison:{상태:'관측비교',호가차이율:0,표본수:3,입력층:8},
        ref:{전용면적:59,층:8},price_kind:'asking',budget_fit:{status:'unknown',reason:'가정 확인'}};
      _laApplyResponse(_SALE_TYPES.join(','),{asof:'2026-09-28',meta:{private_access:true,duplicate_records_collapsed:1},listings:[
        {...base,key:'급매:merged-1',유형:'급매',단지명:'통합인증단지',source:'baroezip',
          listing_aliases:['급매:merged-1','찐매물:merged-1'],source_record_count:2,supplier_flags:['urgent','certified']},
        {...base,key:'일반매물:normal-1',유형:'일반매물',단지명:'통합일반단지',동:'상계동',source:'hanbang',supplier_flags:[]},
      ]});
    });
    assert.equal(await page.locator('#laList .ms-row').count(),2);
    assert.equal(await page.locator('#laList .la-ad-note').filter({hasText:'같은 광고 2건 통합'}).count(),1);
    assert.equal(await page.locator('#laList .ms-row .badge').count(),0,
      '보류된 지역 신호를 매물마다 반복 표시하지 않는다');
    assert.match(await page.locator('#laHoldSummary').textContent(),/지역 신호 확인 전 2건/);
    assert.doesNotMatch(await page.evaluate(()=>_ms.laMap.opt.groupSummary(_laData).nm),/판단 보류/,
      '묶음 행에도 보류 배지를 다시 표시하지 않는다');
    await page.evaluate(()=>{_ms.laMap.coords={0:[37.56,126.99],1:[37.56,126.99]};renderMsList('laMap',[]);});
    assert.match(await page.locator('#laList').textContent(),/현재 지도 범위에는 조건에 맞는 매물이 없습니다/);
    assert.equal(await page.locator('#laList button').filter({hasText:'조건에 맞는 전체 2건 지도에서 보기'}).count(),1);
    await page.evaluate(()=>renderAllListings());
    await page.evaluate(()=>{_laSaleFilter='certified';renderAllListings();});
    assert.match(await page.locator('#laHoldSummary').textContent(),/지역 신호 확인 전 1건/,
      '필터 뒤 요약 건수는 현재 표시 목록과 같아야 한다');
    await page.evaluate(()=>{_laSaleFilter='all';renderAllListings();});
    const waiting=await page.evaluate(()=>{
      const original=_laDisplayed, types=_laCurrentTypes;
      const rows=original.listings.map(row=>({...row,지역신호보류사유:'source_stale',asof:original.asof,
        region_signal:{grade:'BUY',previous:true,asof:original.asof,region_id:'kb:1114000000'}}));
      _laApplyResponse(types,{...original,listings:rows});
      const opt=_ms.laMap.opt, mixed=[rows[0],{...rows[1],region_signal:null}];
      const result={badges:[...document.querySelectorAll('#laList .ms-row .listing-kb')].map(n=>n.innerText),
        hold:document.getElementById('laHoldSummary').textContent,popup:opt.label(rows[0]),expanded:opt.detail(rows[0]),
        stale:opt.label({...rows[0],stale:true}),groupQuote:opt.popupQuote(rows[0]),
        grouped:opt.groupSummary(rows).sub,groupPopup:opt.groupSignal(rows),
        different:opt.groupSummary(mixed).sub+opt.groupSignal(mixed)};
      _laApplyResponse(types,original);
      return result;
    });
    assert.equal(waiting.badges.length,2);
    for(const text of [...waiting.badges,waiting.popup,waiting.grouped,waiting.groupPopup]){
      assert.match(text,/지역 · 직전 매수/);
      assert.match(text,/KB 2026-09-28 기준/);
    }
    assert.match(waiting.stale,/지난 호가 5억원/);
    assert.match(waiting.groupQuote,/호가 5억원.*전용 59㎡.*8층/);
    assert.equal(waiting.hold,'');
    assert.doesNotMatch(waiting.expanded,/지역 신호 확인 전|KB 관측 지연/);
    assert.doesNotMatch(waiting.different,/직전 매수/);
    // Keep the same active filter through a KB publication, without rewriting the underlying grade.
    const rollover=await page.evaluate(()=>{
      const original=_laDisplayed, types=_laCurrentTypes, oldBuy=_laBuyOnly;
      const button=document.getElementById('laBuyQuick');
      const snapshot=()=>({keys:_ms.laMap.items.map(x=>x.key).sort(),
        count:document.getElementById('laBuyCount').textContent,pressed:button.getAttribute('aria-pressed'),
        status:document.getElementById('laStatus').textContent,labels:document.getElementById('laList').innerText});
      const sample=(grade,key)=>({...original.listings[0],key,단지명:key,시그널:'HELD',판정상태:'held',
        지역코드:'11140',지역신호보류사유:'source_stale',asof:original.asof,
        region_signal:{grade,previous:true,asof:original.asof,region_id:'kb:1114000000'}});
      const items=[sample('BUY','급매:one'),sample('STRONG_BUY','급매:two'),sample('WATCH','급매:three'),
        {...sample('BUY','급매:conflict'),source_conflict:true},
        {...sample('BUY','급매:missing'),지역신호보류사유:'market_inputs_missing'}];
      items[2].region_signal.watch_code='near';
      _laBuyOnly=false;
      _laApplyResponse(types,{...original,listings:items});
      const before=snapshot();
      button.click();
      const waiting=snapshot(), raw=_ms.laMap.items.map(x=>x.시그널), otherMenu=_mtBuyOnly;
      const asof='2026-10-05';
      _laApplyResponse(types,{...original,asof,listings:items});
      const raced=snapshot();
      const fresh=items.slice(0,3).map((row,i)=>{
        const grade=i===2?'BUY':'WATCH';
        return {...row,asof,시그널:grade,판정상태:'ready',지역신호보류사유:null,
          region_signal:{...row.region_signal,previous:false,grade,asof}};
      });
      _laApplyResponse(types,{...original,asof,listings:fresh});
      const current=snapshot();
      _laApplyResponse(types,{...original,asof,listings:fresh.slice(0,2),
        meta:{...original.meta,private_access:true,summary_only_sources:['급매']}});
      const scopeStatus=document.getElementById('laStatus').textContent;
      const emptyText=document.getElementById('laEmpty').innerText;
      document.querySelector('#laEmpty button').click();
      const reset=snapshot();
      _laBuyOnly=oldBuy;
      _laApplyResponse(types,original);
      return {before,waiting,raw,raced,current,emptyText,scopeStatus,reset,otherMenu};
    });
    assert.equal(rollover.before.count,'2건');
    assert.match(rollover.before.labels,/직전 관망 · 매수 근접/);
    assert.doesNotMatch(rollover.waiting.labels,/매수 근접/);
    assert.equal(rollover.waiting.pressed,'true');
    assert.equal(rollover.otherMenu,false);
    assert.deepEqual(rollover.waiting.keys,['급매:one','급매:two']);
    assert.deepEqual(rollover.raw,['HELD','HELD']);
    assert.match(rollover.waiting.status,/직전 지역 신호 · KB 2026-09-28 기준/);
    assert.match(rollover.waiting.labels,/직전 강력매수/);
    assert.deepEqual(rollover.raced.keys,[]);
    assert.equal(rollover.current.pressed,'true');
    assert.deepEqual(rollover.current.keys,['급매:three']);
    assert.doesNotMatch(rollover.current.labels,/직전/);
    assert.match(rollover.current.labels,/KB 2026-10-05 기준/);
    assert.match(rollover.emptyText,/매수 필터 해제 · 2건 보기/);
    assert.match(rollover.emptyText,/지역 신호가 확인된 1곳/);
    assert.match(rollover.scopeStatus,/단지 요약만 제공/);
    assert.equal(rollover.reset.pressed,'false');
    assert.equal(rollover.reset.keys.length,2);
    const scopedSignals=await page.evaluate(()=>{
      const original=mapSplit, originalSignal=safeMarketSignal, oldPresale=_presaleList;
      const oldBuyOnly=_mtBuyOnly, oldGrades=_mtGradeSet;
      const seen={};
      try{
        mapSplit=(listId,_mapId,rows,opt)=>{seen[listId]={count:rows.length,html:rows[0]?opt.summary(rows[0]).nm:''};};
        safeMarketSignal=()=> 'STRONG_BUY'; // 동명 지역 조회는 매수여도, 서버가 검증한 보류를 표시해야 한다.
        _presaleList=[{단지명:'동명이인 청약',지역:'강서구',시그널:'HELD',상태:'접수예정'}];
        renderPresale();
        renderAuction([{단지명:'동명이인 경매',region:'강서구',지역시그널:'HELD',입찰상태:'no_bid'}]);
        seen.default={presale:seen.psList,auction:seen.auctionList};
        _mtBuyOnly=true;
        renderPresale();
        renderAuction([{단지명:'동명이인 경매',region:'강서구',지역시그널:'HELD',입찰상태:'no_bid'}]);
        seen.buyOnly={presale:seen.psList.count,auction:seen.auctionList.count};
        _mtBuyOnly=false;_mtGradeSet=new Set(['A']);
        renderPresale();
        renderAuction([{단지명:'동명이인 경매',region:'강서구',지역시그널:'HELD',입찰상태:'no_bid'}]);
        seen.gradeOnly={presale:seen.psList.count,auction:seen.auctionList.count};
        return seen;
      }finally{mapSplit=original;safeMarketSignal=originalSignal;_presaleList=oldPresale;
        _mtBuyOnly=oldBuyOnly;_mtGradeSet=oldGrades;}
    });
    assert.match(scopedSignals.default.presale.html,/지역 신호 · 판단 보류/);
    assert.match(scopedSignals.default.auction.html,/지역 신호 · 판단 보류/);
    assert.deepEqual(scopedSignals.buyOnly,{presale:0,auction:0});
    assert.deepEqual(scopedSignals.gradeOnly,{presale:1,auction:1});
    const regionFilter=await page.evaluate(()=>{
      const original=mapSplit, oldList=_presaleList, oldGrades=_mtGradeSet;
      const oldBuyOnly=_mtBuyOnly, oldFocus=_focusRegion;
      const hadChoice=Object.hasOwn(_mtRegionChoice,'psMtFilter');
      const oldChoice=_mtRegionChoice.psMtFilter, seen=[];
      try{
        mapSplit=(listId,_mapId,rows)=>{if(listId==='psList') seen.push(rows.map(row=>row['단지명']));};
        _presaleList=[
          {단지명:'서울 중구 청약',시도:'서울',지역:'중구',상태:'접수예정',시그널:'HELD'},
          {단지명:'인천 중구 청약',시도:'인천',지역:'중구',상태:'접수예정',시그널:'HELD'},
        ];
        _mtGradeSet=new Set(['A','B','C','D','E']); _mtBuyOnly=false; _focusRegion=null;
        delete _mtRegionChoice.psMtFilter;
        renderPresale();
        const options=[...document.querySelectorAll('#psMtFilter .mt-region-option span')].map(option=>option.textContent.trim());
        const choose=(sido,checked)=>{
          const input=[...document.querySelectorAll('#psMtFilter .mt-region input')].find(input=>input.value===JSON.stringify([sido,'중구']));
          input.checked=checked; input.dispatchEvent(new Event('change'));
        };
        choose('서울',true);
        choose('인천',true);
        choose('서울',false);
        renderPresale();
        const retained=[...document.querySelectorAll('#psMtFilter .mt-region input:checked')].map(input=>input.value);
        document.querySelector('#psMtFilter .mt-region-reset').click();
        return {options,seen,retained};
      }finally{
        mapSplit=original; _presaleList=oldList; _mtGradeSet=oldGrades;
        _mtBuyOnly=oldBuyOnly; _focusRegion=oldFocus;
        if(hadChoice) _mtRegionChoice.psMtFilter=oldChoice;
        else delete _mtRegionChoice.psMtFilter;
      }
    });
    assert.deepEqual(regionFilter.options,['서울 중구','인천 중구']);
    assert.deepEqual(regionFilter.seen,[
      ['서울 중구 청약','인천 중구 청약'],
      ['서울 중구 청약'],
      ['서울 중구 청약','인천 중구 청약'],
      ['인천 중구 청약'],
      ['인천 중구 청약'],
      ['서울 중구 청약','인천 중구 청약'],
    ]);
    assert.deepEqual(regionFilter.retained,[JSON.stringify(['인천','중구'])]);
    await page.evaluate(()=>{
      window._multiRegionTest={data:_laData,choice:_mtRegionChoice.laMtFilter,buy:_mtBuyOnly,
        display:document.getElementById('view-all').style.display,
        more:document.getElementById('laMoreFilters').className};
      _laData=[{시도:'서울',지역:'중구'},{시도:'인천',지역:'중구'},{시도:'서울',지역:'강남구'}];
      _mtRegionChoice.laMtFilter=[]; _mtBuyOnly=false;
      window._multiRegionTest.initialKey=_laViewKey(_laCurrentTypes);
      document.getElementById('view-all').style.display='block';
      document.getElementById('laMoreFilters').classList.add('open');
      window._multiRegionRender=()=>{
        renderMtFilter('laMtFilter',window._multiRegionRender);
        window._multiRegionMatches=_laData.filter(row=>_mtPass('HELD',null,row,'laMtFilter')).map(_mtRegionLabel);
      };
      window._multiRegionRender();
    });
    await page.locator('#laMapSwitch').click();
    assert.equal(await page.locator('#laMap').isVisible(),true);
    assert.equal(await page.locator('#laList').isVisible(),false);
    const popupLayout=await page.evaluate(()=>{
      const map=document.getElementById('laMap'),controls=document.createElement('div'),popup=document.createElement('div');
      controls.className='ms-map-cta';controls.textContent='이 지역 매물 다시 찾기';
      popup.className='leaflet-popup';
      popup.innerHTML='<div class="leaflet-popup-content"><b>테스트단지</b><div style="height:600px">매물 8개</div></div>';
      map.append(controls,popup);
      const content=popup.firstElementChild;
      const hidden=getComputedStyle(controls).visibility==='hidden';
      content.scrollTop=content.scrollHeight;
      const fits=content.clientHeight>0&&content.clientHeight<=map.clientHeight-170&&content.scrollTop>0;
      popup.remove();
      const restored=getComputedStyle(controls).visibility==='visible';
      controls.remove();
      return {hidden,fits,restored};
    });
    assert.deepEqual(popupLayout,{hidden:true,fits:true,restored:true});
    await page.locator('#laMapSwitch').click();
    assert.equal(await page.locator('#laList').isVisible(),true);
    await page.locator('#laMtFilter .mt-region > summary').click();
    await page.locator('#laMtFilter').getByRole('checkbox',{name:'서울 중구',exact:true}).check();
    assert.equal(await page.locator('#laMtFilter .mt-region').getAttribute('open'),'');
    assert.equal(await page.locator('#laMtFilter').getByRole('checkbox',{name:'서울 중구',exact:true}).evaluate(el=>el===document.activeElement),true);
    await page.locator('#laMtFilter').getByRole('checkbox',{name:'인천 중구',exact:true}).check();
    assert.deepEqual(await page.evaluate(()=>window._multiRegionMatches),['서울 중구','인천 중구']);
    assert.equal(await page.evaluate(()=>_laViewKey(_laCurrentTypes)!==window._multiRegionTest.initialKey),true,
      '복수 지역 선택이 바뀌면 매물 캐시 화면 키도 바뀌어야 한다');
    assert.match(await page.locator('#laMtFilter .mt-region-summary').textContent(),/외 1곳/);
    for(const width of [180,360,1280]){
      await page.setViewportSize({width,height:800});
      await page.evaluate(()=>new Promise(requestAnimationFrame));
      const bounds=await page.locator('#laMtFilter .mt-region-menu').boundingBox();
      assert(bounds.x>=0 && bounds.x+bounds.width<=width,`multi-region menu overflows ${width}px: ${JSON.stringify(bounds)}`);
      assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),true,
        `multi-region filter must not widen the page at ${width}px`);
    }
    await page.setViewportSize({width:360,height:800});
    await page.locator('#laMtFilter').getByRole('checkbox',{name:'인천 중구',exact:true}).focus();
    await page.keyboard.press('Escape');
    assert.equal(await page.locator('#laMtFilter .mt-region').getAttribute('open'),null);
    assert.equal(await page.locator('#laMtFilter .mt-region > summary').evaluate(el=>el===document.activeElement),true);
    await page.locator('#laMtFilter .mt-region > summary').click();
    await page.locator('#laMtFilter .mt-region-reset').click();
    assert.deepEqual(await page.evaluate(()=>window._multiRegionMatches),['서울 중구','인천 중구','서울 강남구']);
    assert.equal(await page.locator('#laMtFilter .mt-region-summary').textContent(),'전체 지역');
    await page.evaluate(()=>{
      const old=window._multiRegionTest; _laData=old.data; _mtBuyOnly=old.buy;
      if(old.choice===undefined) delete _mtRegionChoice.laMtFilter; else _mtRegionChoice.laMtFilter=old.choice;
      document.getElementById('view-all').style.display=old.display;
      document.getElementById('laMoreFilters').className=old.more;
      renderAllListings();
      delete window._multiRegionTest; delete window._multiRegionRender; delete window._multiRegionMatches;
    });
    assert.equal(await page.locator('#psShowPast').isChecked(),false);
    assert.equal(await page.locator('#psShowPast').getAttribute('role'),'switch');
    assert.equal(await page.locator('#psShowPast').getAttribute('aria-checked'),'false');
    const presaleToggle=await page.locator('.ps-past-toggle').evaluate(el=>{
      const view=document.getElementById('view-presale'), previous=view.style.display;
      view.style.display='block';
      const result={width:el.getBoundingClientRect().width,height:el.getBoundingClientRect().height,
        switchWidth:el.querySelector('input').getBoundingClientRect().width};
      view.style.display=previous;
      return result;
    });
    assert(presaleToggle.height>=44 && presaleToggle.switchWidth>=40,
      `presale toggle touch target is too small: ${JSON.stringify(presaleToggle)}`);
    const modelPrice=await page.evaluate(async()=>{
      const previous=window.fetch, host=document.createElement('div');
      host.id='psTypeFixture'; document.body.append(host);
      try {
        window.fetch=async()=>new Response(JSON.stringify({types:[
          {주택형:'084A',공급면적:112,분양가:70000,메리트:-25,특공유형:{신혼부부:12}}
        ]}));
        await loadPsTypes('fixture',host.id);
        return host.textContent;
      } finally {window.fetch=previous; host.remove();}
    });
    assert.match(modelPrice,/최고 분양가.*084A.*70,000만원.*공급 112㎡/);
    assert.doesNotMatch(modelPrice,/메리트|시세대비|25%|저렴/);
    const presaleLifecycle=await page.evaluate(()=>{
      const original=mapSplit, oldList=_presaleList, oldBuyOnly=_mtBuyOnly, oldGrades=_mtGradeSet, oldFocus=_focusRegion;
      const hadChoice=Object.hasOwn(_mtRegionChoice,'psMtFilter'), oldChoice=_mtRegionChoice.psMtFilter;
      const toggle=document.getElementById('psShowPast'), seen=[];
      try{
        delete _mtRegionChoice.psMtFilter;
        mapSplit=(listId,_mapId,rows)=>{if(listId==='psList') seen.push(rows.map(row=>row['상태']));};
        _presaleList=['완료','접수예정','계약중','접수중','계약예정','당첨발표','발표대기','공고'].map(status=>({
          단지명:status,지역:'테스트구',상태:status,시그널:'HELD'}));
        _mtBuyOnly=false; _mtGradeSet=new Set(['A','B','C','D','E']); _focusRegion=null;
        renderPresale();
        toggle.checked=true; togglePresaleStatus(toggle);
        const enabledAria=toggle.getAttribute('aria-checked');
        toggle.checked=false; togglePresaleStatus(toggle);
        return {seen,enabledAria,disabledAria:toggle.getAttribute('aria-checked')};
      }finally{
        mapSplit=original; _presaleList=oldList; _mtBuyOnly=oldBuyOnly;
        _mtGradeSet=oldGrades; _focusRegion=oldFocus; toggle.checked=false;
        if(hadChoice) _mtRegionChoice.psMtFilter=oldChoice; else delete _mtRegionChoice.psMtFilter;
      }
    });
    assert.deepEqual(presaleLifecycle,{seen:[
      ['접수예정'],
      ['접수중','접수예정','발표대기','당첨발표','계약예정','계약중','완료'],
      ['접수예정']
    ],enabledAria:'true',disabledAria:'false'});
    assert.match(await page.locator('#laList').textContent(),/전용 59㎡/);
    assert.match(await page.locator('#laList').textContent(),/호가 5억원.*전용 59㎡/);
    assert.match(await page.locator('#laList').textContent(),/서울 테스트구 상계동/);
    assert.doesNotMatch(await page.locator('#laList').textContent(),/바로이집|공급사 인증 표시/);
    assert.match(await page.locator('#laList .ms-row').first().textContent(),/실거래 중앙값과 같음/);
    assert.doesNotMatch(await page.locator('#laList .ms-row').first().textContent(),/할인율 아님/);
    assert.equal(await page.locator('#laTypeChips').getByRole('button',{name:'매매',exact:true}).getAttribute('aria-pressed'),'true');
    assert.equal(await page.locator('#laTypeChips').getByRole('button',{name:'찐매물',exact:true}).count(),0);
    assert.equal(await page.locator('#laMoreFilters').isVisible(),false);
    await page.locator('#laEvidenceQuick').click();
    assert.equal(await page.locator('#laEvidenceQuick').getAttribute('aria-pressed'),'true');
    await page.getByRole('button',{name:'가격차 필터 해제'}).click();
    await page.evaluate(()=>{
      const home=_laData.find(row=>row.key==='일반매물:normal-1');
      home.price_screen={candidate:true};
    });
    await page.locator('#laEvidenceQuick').click();
    assert.equal(await page.locator('#laList .ms-row').count(),1);
    assert.match(await page.locator('#laList').textContent(),/통합일반단지.*가격차 후보/);
    assert.equal(await page.locator('#laSaleFilter').inputValue(),'evidence');
    await page.evaluate(()=>{delete _laData.find(row=>row.key==='일반매물:normal-1').price_screen;});
    await page.locator('#laUrgentQuick').click();
    assert.equal(await page.locator('#laUrgentQuick').getAttribute('aria-pressed'),'true');
    assert.equal(await page.locator('#laList .ms-row').count(),1);
    assert.match(await page.locator('#laList').textContent(),/통합인증단지/);
    await page.locator('#laUrgentQuick').press('Enter');
    assert.equal(await page.locator('#laUrgentQuick').getAttribute('aria-pressed'),'false');
    assert.equal(await page.locator('#laList .ms-row').count(),2);
    await page.locator('#laMoreBtn').click();
    await page.locator('#laSaleFilter').selectOption('certified');
    assert.equal(await page.locator('#laList .ms-row').count(),1);
    assert.match(await page.locator('#laList').textContent(),/통합인증단지/);
    await page.locator('#laSaleFilter').selectOption('all');
    assert.equal(await page.locator('#laList .ms-row').count(),2);
    await page.evaluate(()=>{
      window.__uiWatchClicks=0;
      window.__watchToggleOriginal=toggleListingWatch;
      window.__focusPinOriginal=_focusPinOnly;
      toggleListingWatch=()=>{window.__uiWatchClicks++};
      _focusPinOnly=async()=>{};
    });
    const pinLabels=await page.evaluate(()=>{
      const opt=_ms.laMap.opt;
      const sample={..._ms.laMap.items[0],총액:50600,유형:'일반매물'};
      return [opt.pinPrice(sample),opt.pinPrice({...sample,stale:true}),opt.pinPrice({...sample,source_conflict:true}),
        opt.pinPrice({...sample,유형:'경매'}),opt.pinPrice({...sample,총액:null}),opt.pinAction(sample)];
    });
    assert.deepEqual(pinLabels.slice(0,5),['5억 600만원','','','','']);
    assert.match(pinLabels[5],/data-report-key/);
    const firstSale=page.locator('#laList .ms-row').first();
    await firstSale.locator('.watch-btn').click();
    assert.equal(await page.evaluate(()=>window.__uiWatchClicks),1);
    assert.equal(await firstSale.getAttribute('aria-expanded'),'false');
    await firstSale.locator('.nm').click();
    assert.equal(await firstSale.getAttribute('aria-expanded'),'true');
    assert.match(await page.locator('#laList .ms-detail:visible').textContent(),/같은 전용면적·인근 층 실거래 중앙값 대비 차이 없음/);
    assert.equal(await page.locator('#laList .ms-detail .la-detail-fact').count(),2);
    assert.equal(await page.locator('#laList .ms-detail .la-detail-actions button').count(),1);
    assert.equal(await page.locator('#laList .ms-detail .tx-costs').count(),0);
    assert.equal(calls.filter(x=>x==='/api/listing-costs').length,0);
    const watchLayout=await firstSale.evaluate(el=>({row:el.getBoundingClientRect().width,
      watch:el.querySelector('.la-watch').getBoundingClientRect().width,
      right:el.querySelector('.la-watch').getBoundingClientRect().right,
      rowRight:el.getBoundingClientRect().right}));
    assert(watchLayout.watch<watchLayout.row/2 && watchLayout.right<=watchLayout.rowRight,
      `watch action must not fill the list width: ${JSON.stringify(watchLayout)}`);
    assert.equal(await page.locator('#laList .la-address-edit').count(),0);
    assert.equal(calls.filter(x=>x==='/api/listing-locality').length,0);
    const listScrollBeforeReport=await page.locator('#laList').evaluate(el=>el.scrollTop);
    const selectedReportKey=await page.evaluate(()=>{
      const button=[...document.querySelectorAll('#laList .ms-detail .la-detail-actions button')]
        .find(el=>el.getClientRects().length);
      if(!button) throw new Error('visible report action missing');
      const key=button.dataset.reportKey;
      button.click();
      return key;
    });
    await page.locator('#v2ReportBody').getByText('살 때 드는 돈은?',{exact:true}).waitFor();
    assert.equal(await page.locator('#v2ReportBody .lr-actions #v2Funds').count(),1);
    assert.equal(await page.locator('#v2ReportBody .lr-nav [aria-current]').getAttribute('data-report-section'),'lrPrice');
    assert.equal(await page.locator('#v2ReportBody .tx-costs').evaluate(el=>el.open),false);
    assert.equal(calls.filter(x=>x==='/api/listing-costs').length,0);
    await page.locator('#v2ReportBody .tx-costs summary').click();
    await page.locator('#v2ReportBody .tx-costs summary').getByText(/취득세·총매입 보류/).waitFor();
    assert.equal(await page.locator('#v2ReportBody .tx-costs .tx-row').count(),4);
    assert.doesNotMatch(await page.locator('#v2ReportBody .tx-costs .tx-costs-body').textContent(),/취득세\s*500만|총매입가\s*51,600만|부대 합계\s*1,600만/);
    assert.match(await page.locator('#v2ReportBody .tx-costs .tx-costs-body').textContent(),/현재 세율·규제 적용 또는 주택수를 검증하지 못해/);
    assert.match(await page.locator('#v2ReportBody .tx-costs .tx-note').last().textContent(),/세율·규제 최신성 미검증.*주택수 미입력/);
    assert.doesNotMatch(await page.locator('#v2ReportBody .tx-costs .tx-note').last().textContent(),/감면 반영|규제 기준일|생애최초/);
    assert.equal(calls.filter(x=>x==='/api/listing-costs').length,1);
    await page.locator('#v2ReportDlg').getByRole('button',{name:'리포트 닫기'}).click();
    await page.waitForTimeout(50);
    const returnedReportKey=await page.evaluate(()=>document.activeElement?.dataset.reportKey);
    assert.equal(returnedReportKey,selectedReportKey,
      `report focus mismatch: expected ${selectedReportKey}, got ${returnedReportKey}`);
    assert.equal(await page.locator('#laList').evaluate(el=>el.scrollTop),listScrollBeforeReport);
    assert.equal(await firstSale.getAttribute('aria-expanded'),'true');
    costsVerified=true;
    await page.evaluate(()=>SignalV2.openListing('일반매물:synthetic-hb-1'));
    await page.locator('#v2ReportBody .tx-costs summary').click();
    await page.locator('#v2ReportBody .tx-costs .tx-costs-body').getByText('총매입가', {exact:false}).waitFor();
    assert.match(await page.locator('#v2ReportBody .tx-costs summary').textContent(),/총매입/);
    assert.match(await page.locator('#v2ReportBody .tx-costs .tx-costs-body').textContent(),/취득세\s*500만/);
    assert.match(await page.locator('#v2ReportBody .tx-costs .tx-note').textContent(),/생애최초 취득세 감면/);
    await page.locator('#v2ReportDlg').getByRole('button',{name:'리포트 닫기'}).click();
    await page.evaluate(()=>SignalV2.openListing('일반매물:cost-held'));
    await page.locator('#v2ReportBody').getByText(/비용 추정을 보류합니다/).waitFor();
    assert.equal(await page.locator('#v2ReportBody .tx-costs').count(),0);
    await page.locator('#v2ReportDlg').getByRole('button',{name:'리포트 닫기'}).click();
    await firstSale.locator('.nm').click();
    assert.equal(await firstSale.getAttribute('aria-expanded'),'false');
    await page.evaluate(()=>{ toggleListingWatch=window.__watchToggleOriginal; _focusPinOnly=window.__focusPinOriginal; });
    for(const width of [180,360,390,1280]){
      await page.setViewportSize({width,height:800});
      const layout=await page.evaluate(()=>({viewport:innerWidth,document:document.documentElement.scrollWidth,
        list:document.getElementById('laList').scrollWidth,available:document.getElementById('laList').clientWidth}));
      assert(layout.document<=layout.viewport && layout.list<=layout.available,
        `unified sale list overflow ${width}: ${JSON.stringify(layout)}`);
    }
    await page.setViewportSize({width:360,height:800});
    await page.evaluate(()=>{
      window.__savedLaData=_laData;
      const first=_laData.find(x=>x.key==='급매:merged-1');
      const second={...first,key:'급매:merged-2',총액:80000,평형:34,
        ref:{...first.ref,전용면적:84,complex_no:'same-complex'}};
      _laData=[{...first,ref:{...first.ref,complex_no:'same-complex'}},second,
        _laData.find(x=>x.key==='일반매물:normal-1')];
      renderAllListings();
    });
    const groupedSale=page.locator('#laList .ms-group-head');
    const singleSale=page.locator('#laList > .ms-row');
    assert.equal(await groupedSale.count(),1);
    assert.equal(await singleSale.count(),1);
    assert.match(await groupedSale.textContent(),/통합인증단지.*단지 내 광고 2건.*호가 5억원~8억원.*전용 59~84㎡.*서울 테스트구/);
    assert.match(await singleSale.textContent(),/통합일반단지.*호가 5억원.*전용 59㎡.*서울 테스트구 상계동/);
    assert.match(await page.locator('#laList .ms-viewport-hint').textContent(),/3건 · 1개 묶음/);
    const partialGroup=await page.evaluate(()=>{
      const rows=_laData.slice(0,2);
      return _ms.laMap.opt.groupSummary([rows[0],{...rows[1],총액:null}]).right;
    });
    assert.match(partialGroup,/호가 5억원.*1\/2건 확인/);
    const mixed=await page.evaluate(()=>{
      const rows=_laData.slice(0,2).map((r,i)=>({...r,stale:!i,ref:{...r.ref,전용면적:i?84.63:58.59}}));
      return [_ms.laMap.opt.groupSummary(rows).right,
        _ms.laMap.opt.groupSummary(rows.map(r=>({...r,stale:true}))).right];
    });
    assert.match(mixed[0],/호가 8억원.*전용 58.59~84.63㎡.*1\/2건 확인/);
    assert.doesNotMatch(mixed[0],/5억원/);
    assert.match(mixed[1],/지난 호가 5억원~8억원/);

    const precision=await page.evaluate(()=>{
      const rows=_laData.slice(0,2);
      const quotes=rows.map((r,i)=>({...r,총액:50234+i}));
      return [_ms.laMap.opt.groupSummary(quotes).right,_laRowPrice(quotes[0])];
    });
    assert.match(precision[0],/5억 234만원~5억 235만원/);
    assert.match(precision[1],/5억 234만원/);
    assert.equal(await groupedSale.getAttribute('aria-expanded'),'false');
    await groupedSale.click();
    assert.equal(await groupedSale.getAttribute('aria-expanded'),'true');
    assert.equal(await page.locator('#laList .ms-group-body .ms-row:visible').count(),2);
    await groupedSale.click();
    assert.equal(await page.locator('#laList .ms-group-body .ms-row:visible').count(),0);
    const groupedLayout=await groupedSale.evaluate(el=>({groupWidth:el.getBoundingClientRect().width,
      parentWidth:el.parentElement.parentElement.getBoundingClientRect().width,
      scrollWidth:el.scrollWidth,clientWidth:el.clientWidth}));
    assert(groupedLayout.groupWidth<=groupedLayout.parentWidth && groupedLayout.scrollWidth<=groupedLayout.clientWidth,
      `group summary must fit the list: ${JSON.stringify(groupedLayout)}`);
    await page.setViewportSize({width:180,height:800});
    const narrowGroup=await groupedSale.evaluate(el=>({scrollWidth:el.scrollWidth,clientWidth:el.clientWidth}));
    assert(narrowGroup.scrollWidth<=narrowGroup.clientWidth,`group summary must reflow at 180px: ${JSON.stringify(narrowGroup)}`);
    await page.evaluate(()=>{
      const st=_ms.laMap;
      st.items=[{유형:'일반매물',단지명:'매매 후보'},
        {유형:'청약',단지명:'청약 후보'}, {유형:'경매',단지명:'경매 후보'}];
      st.opt={sectionOf:_laCategory,summary:x=>({nm:x.단지명}),detail:()=>''};
      st.locating=false;
      renderMsList('laMap',[0,1,2]);
    });
    assert.deepEqual(await page.locator('#laList .ms-section-label').allTextContents(),
      ['매매 · 1건','청약 · 1건','경매 · 1건']);
    assert.match(await page.locator('#laList .ms-viewport-hint').textContent(),/유형별로 정렬/);
    const sectionLayout=await page.locator('#laList .ms-section-label').first().evaluate(el=>({
      scrollWidth:el.scrollWidth,clientWidth:el.clientWidth}));
    assert(sectionLayout.scrollWidth<=sectionLayout.clientWidth,
      `mixed-type section must reflow at 180px: ${JSON.stringify(sectionLayout)}`);
    await page.evaluate(()=>{_laData=window.__savedLaData;renderAllListings();});
    assert.equal(nickPayloads.length,0);
    assert.equal(explanationPayloads.length,0);
    await page.evaluate(()=>SignalV2.openListing('일반매물:synthetic-hb-1'));
    assert.equal(await page.locator('[data-v2-quick-question]').count(),0);
    assert.match(await page.locator('.lr-highlights').textContent(),/현재 판매 여부는 확인되지/);
    await page.locator('#v2ReportBody .v2-report-evidence > summary').click();
    assert.equal(nickPayloads.length,0);
    assert.equal(explanationPayloads.length,0);
    await page.locator('#v2ReportBody').getByRole('button',{name:'쉽게 설명',exact:true}).click();
    await page.locator('#v2ListingExplanation').getByText(/거래 표본의 한계/).waitFor();
    assert.match(await page.locator('#v2ListingExplanation').textContent(),/근거: 국토부 실거래/);
    assert.deepEqual(explanationPayloads.at(-1),{type:'listing',key:'일반매물:synthetic-hb-1',mode:'easy'});
    assert.equal(nickPayloads.length,0);
    const locationCalls=calls.filter(path=>path==='/api/listing-location').length;
    await page.locator('#v2ReportBody').getByRole('button',{name:'입지 다시 확인'}).click();
    await page.locator('#v2LocationResult').getByText(/테스트역 · 도보 약 8분/).waitFor();
    assert.match(await page.locator('#v2LocationResult').textContent(),/통학구역 후보 · 테스트초/);
    assert.match(await page.locator('#v2LocationResult').textContent(),/보행 경로 620m/);
    assert.match(await page.locator('#v2LocationResult').textContent(),/저장된 직장 위치가 없어 계산하지 않았어요/);
    assert.equal(await page.locator('#v2WorkSetup').isVisible(),true);
    assert.equal(calls.filter(path=>path==='/api/listing-location').length,locationCalls+1);
    assert.equal(nickPayloads.length,0);
    await page.locator('#v2ReportBody').getByText('관심 기록·비교·리포트 저장',{exact:true}).click();
    await page.locator('#v2ReportBody').getByRole('button',{name:'이 리포트 저장'}).click();
    await page.locator('#v2SaveReportStatus').getByText(/저장했습니다/).waitFor();
    await page.locator('#v2ReportBody').getByRole('button',{name:'네, 충분했어요'}).click();
    assert.deepEqual(eventPayloads.filter(x=>x.name==='report_task_feedback').at(-1),
      {name:'report_task_feedback',props:{type:'listing',answer:'yes'}});
    assert.equal(await page.locator('#v2ReportBody').getByRole('button',{name:'아니요, 더 필요해요'}).isDisabled(),true);
    const reportFetches=calls.filter(path=>path==='/api/v2/listings/report').length;
    await page.locator('#v2ReportBody').getByRole('button',{name:'저장본 보기'}).click();
    await page.locator('#v2ReportBody').getByRole('button',{name:'당시 리포트 보기'}).click();
    await page.locator('#v2ReportBody').getByText(/저장 당시 · 한방테스트단지/).waitFor();
    assert.match(await page.locator('#v2ReportBody').textContent(),/현재 호가·판매 여부/);
    assert.equal(calls.filter(path=>path==='/api/v2/listings/report').length,reportFetches);
    assert.equal(nickPayloads.length,0);
    await page.locator('#v2ReportBody').getByRole('button',{name:'저장본 목록으로'}).click();
    page.once('dialog', dialog=>dialog.dismiss());
    await page.locator('#v2ReportBody').getByRole('button',{name:'저장본 삭제'}).click();
    assert.equal(await page.locator('#v2ReportBody').getByRole('button',{name:'당시 리포트 보기'}).count(),1);
    page.once('dialog', dialog=>dialog.accept());
    await page.locator('#v2ReportBody').getByRole('button',{name:'저장본 삭제'}).click();
    await page.locator('#v2ReportBody').getByText('저장한 리포트가 없습니다.').waitFor();
    await page.locator('#v2ReportDlg').getByRole('button',{name:'리포트 닫기'}).click();
    await page.evaluate(()=>SignalV2.openListing('일반매물:synthetic-hb-1'));
    await page.locator('#v2ReportBody').getByText('관심 기록·비교·리포트 저장',{exact:true}).click();
    await page.locator('#v2ReportBody').getByRole('button',{name:'내 계정에서 열기 링크 복사'}).waitFor();
    await page.evaluate(()=>{
      Object.defineProperty(navigator,'clipboard',{configurable:true,value:{writeText:async value=>{window.__copiedReportLink=value;}}});
    });
    await page.locator('#v2ReportBody').getByRole('button',{name:'내 계정에서 열기 링크 복사'}).click();
    await page.getByText('링크를 복사했습니다.',{exact:false}).waitFor();
    const link=await page.evaluate(()=>window.__copiedReportLink);
    assert.equal(new URL(link).searchParams.get('listing'),'일반매물:synthetic-hb-1');
    assert.equal(new URL(link).hash,'#all');
    assert.equal(new URL(link).searchParams.has('invite'),false);
    await page.locator('#v2ReportDlg').getByRole('button',{name:'리포트 닫기'}).click();
    await page.evaluate(value=>{
      history.replaceState(null,'',value);
      SignalV2.openInitialLink();
    },link);
    await page.locator('#v2ReportBody').getByText('한방테스트단지',{exact:false}).waitFor();
    assert.equal(await page.locator('#v2ReportDlg').evaluate(el=>el.open),true);
    await page.locator('#v2ReportDlg').getByRole('button',{name:'리포트 닫기'}).click();
    await page.waitForFunction(()=>!new URLSearchParams(location.search).has('listing'));
    await page.evaluate(()=>{
      history.replaceState(null,'','/?listing='+encodeURIComponent('일반매물:forbidden')+'#all');
      SignalV2.openInitialLink();
    });
    await page.locator('#v2ReportBody').getByText('이 매물에 접근할 수 없습니다.').waitFor();
    await page.locator('#v2ReportDlg').getByRole('button',{name:'리포트 닫기'}).click();
    await page.waitForFunction(()=>!new URLSearchParams(location.search).has('listing'));
    await page.evaluate(()=>SignalV2.openListing('일반매물:location-fail'));
    await page.locator('#v2ReportBody').getByRole('button',{name:'입지 다시 확인'}).click();
    await page.locator('#v2LocationResult').getByText(/자료를 불러오지 못했습니다/).waitFor();
    assert.match(await page.locator('#lrPrice').textContent(),/가격 비교에 필요한 거래가 부족해요/);
    await page.evaluate(()=>SignalV2.openListing('일반매물:profile-fail'));
    await page.locator('#v2ReportBody').getByText(/내 예산 정보를 지금 불러오지 못했어요/).waitFor();
    assert.match(await page.locator('#lrPrice').textContent(),/가격 비교에 필요한 거래가 부족해요/);
    await page.evaluate(()=>SignalV2.openListing('일반매물:ambiguous-cache'));
    await page.locator('#v2RefreshTrades').waitFor();
    assert.match(await page.locator('#lrPrice').textContent(),/여러 단지나 주소/);
    assert.doesNotMatch(await page.locator('#lrPrice').textContent(),/확인하고 있어요/);
    assert.equal(await page.locator('#v2RefreshTrades').isEnabled(),true);
    assert.equal(calls.filter(path=>path==='/api/v2/listings/report-enrich').length,0);
    await page.evaluate(()=>SignalV2.openListing('일반매물:trade-missing',true));
    await page.waitForFunction(()=>!document.querySelector('#v2RefreshTrades'));
    assert.equal(calls.filter(path=>path==='/api/v2/listings/report-enrich').length,1);
    assert.equal(await page.locator('#v2BackToDiscovery').isVisible(),true);
    await page.evaluate(()=>SignalV2.openListing('일반매물:location-slow'));
    await page.locator('#v2ReportBody').getByRole('button',{name:'입지 다시 확인'}).click();
    await page.evaluate(()=>SignalV2.openListing('일반매물:synthetic-hb-2'));
    await page.locator('#v2ReportBody').getByRole('button',{name:'입지 다시 확인'}).waitFor();
    await page.waitForTimeout(220);
    assert.match(await page.locator('#v2LocationResult').textContent(),/표시 좌표가 없어/);
    await page.locator('#v2ReportDlg').getByRole('button',{name:'리포트 닫기'}).click();
    const beforeAutoLocation=calls.filter(path=>path==='/api/listing-location').length;
    await page.evaluate(()=>SignalV2.openListing('일반매물:location-auto'));
    await page.locator('#v2LocationResult').getByText(/테스트역 · 도보 약 8분/).waitFor();
    assert.equal(calls.filter(path=>path==='/api/listing-location').length,beforeAutoLocation+1);
    await page.locator('#v2ReportDlg').getByRole('button',{name:'리포트 닫기'}).click();
    await page.evaluate(()=>SignalV2.openListing('급매:naver-match'));
    await page.locator('#v2ReportBody .v2-field-link').first().waitFor();
    assert.equal(await page.locator('#v2ReportBody .v2-field-link').first().getAttribute('href'),
      'https://new.land.naver.com/complexes/12345');
    assert.match(await page.locator('#v2ReportBody .v2-report-section').first().textContent(),/3.8% 낮아요/);
    assert.match(await page.locator('#lrBudget').textContent(),/3,000만원 남습니다/);
    assert.equal(await page.locator('#lrPrice .v2-fact-grid').isVisible(),true);
    assert.match(await page.locator('.lr-finance').textContent(),/2억 6,000만원.*월 상환액.*138만원.*4.37%.*157만원/);
    assert.match(await page.locator('#lrPrice').textContent(),/중앙값5억 2,000만원/);
    assert.equal(await page.locator('#lrPrice .lr-price-row').count(),2);
    assert.match(await page.locator('#lrPrice .lr-band').textContent(),/2001년 준공.*8층[\s\S]*가운데 50% 가격대.*5억 1,000만원/);
    assert.equal(await page.locator('.v2-report-price').textContent(),'5억원');
    assert.match(await page.locator('.lr-finance').textContent(),/기존 대출/);
    assert.match(await page.locator('.lr-finance').textContent(),/월 한도 150만원 · 금리 1%p 상승 시 7만원 초과/);
    assert.equal(await page.locator('.lr-actions .watch-btn').count(),1);
    assert.equal(await page.locator('#v2ReportBody .watch-btn').count(),1);
    // Report hierarchy, keyboard jump links and widths are tested independently of the map.
    for (const width of [180,360,768,1280]) {
      await page.setViewportSize({width,height:900});
      await page.locator('#v2ReportBody').evaluate(el=>el.scrollTop=0);
      const layout=await page.locator('#v2ReportBody').evaluate(el=>({scroll:el.scrollWidth,width:el.clientWidth,
        headingDisplay:getComputedStyle(el.querySelector('.v2-report-heading')).display,
        textSize:parseFloat(getComputedStyle(el.querySelector('.v2-muted')).fontSize)}));
      assert(layout.scroll<=layout.width,`report overflow at ${width}: ${JSON.stringify(layout)}`);
      assert.equal(layout.headingDisplay,'block','report header must not inherit app navigation layout');
      assert(layout.textSize>=14);
      assert(await page.locator('#lrBudget,#lrLocation,#lrChecklist').evaluateAll(sections=>
        sections.length===3 && sections.every(el=>parseFloat(getComputedStyle(el).borderTopWidth)>=8)));
      for (const section of ['lrPrice','lrBudget','lrLocation','lrChecklist']) {
        await page.locator(`[data-report-section="${section}"]`).focus();
        await page.keyboard.press('Enter');
        assert.equal(await page.evaluate(()=>document.activeElement.id),section);
        assert.equal(await page.locator('.lr-nav [aria-current]').getAttribute('data-report-section'),section);
        const position=await page.locator('#'+section).evaluate(el=>({top:el.getBoundingClientRect().top,
          navBottom:document.querySelector('.lr-nav').getBoundingClientRect().bottom,
          dialogTop:document.querySelector('#v2ReportDlg').getBoundingClientRect().top,
          toolbarTop:document.querySelector('#v2ReportDlg .v2-top').getBoundingClientRect().top,
          dialogScroll:document.querySelector('#v2ReportDlg').scrollTop}));
        assert(position.top>=position.navBottom-1,`jump heading hidden by nav: ${JSON.stringify(position)}`);
        assert.equal(position.dialogScroll,0,'only report body should scroll, never its close toolbar');
        assert(position.toolbarTop>=position.dialogTop,`toolbar scrolled away: ${JSON.stringify(position)}`);
      }
      if (process.env.SIGNAL_REPORT_SCREENSHOTS && [360,1280].includes(width)) {
        fs.mkdirSync(process.env.SIGNAL_REPORT_SCREENSHOTS,{recursive:true});
        await page.locator('#v2ReportBody').evaluate(el=>el.scrollTop=0);
        await page.screenshot({path:path.join(process.env.SIGNAL_REPORT_SCREENSHOTS,`report-${width}-top.png`)});
        await page.locator('[data-report-section="lrPrice"]').click();
        await page.screenshot({path:path.join(process.env.SIGNAL_REPORT_SCREENSHOTS,`report-${width}-price.png`)});
        for (const section of ['lrBudget','lrLocation']) {
          await page.locator(`[data-report-section="${section}"]`).click();
          await page.screenshot({path:path.join(process.env.SIGNAL_REPORT_SCREENSHOTS,`report-${width}-${section}.png`)});
        }
      }
    }
    await page.setViewportSize({width:360,height:800});
    await page.locator('#v2ReportBody .v2-report-evidence > summary').click();
    const unifiedEvidence=await page.locator('#v2ReportBody .v2-report-more').first().textContent();
    assert.match(unifiedEvidence,/같은 공급사의 현재 수집 호가 4건/);
    assert.match(unifiedEvidence,/같은 원천 매물의 수집 호가 변화/);
    const changes=page.locator('#v2ReportBody .lr-asking-history tbody tr');
    assert.equal(await changes.count(),3);
    assert.match(await changes.first().innerText(),/09\.29 16:00\s+5억원\s+1,000만원 인하/);
    assert.match(await changes.nth(1).innerText(),/09\.29 09:00\s+5억 1,000만원\s+2,000만원 인상/);
    assert.equal(await changes.first().evaluate(el=>el.closest('details').scrollWidth<=el.closest('details').clientWidth+1),true);
    assert.match(unifiedEvidence,/단지 참고 신호 · 판단 보류/);
    assert.match(unifiedEvidence,/지역 신호 매수와 별개/);
    await page.evaluate(()=>SignalV2.openListing('일반매물:issued-report'));
    const pendingSubject=page.locator('#v2ReportBody .v2-report-heading');
    assert.match(await pendingSubject.innerText(),/지역 · 직전 매수\s+KB 2026-09-28 기준/);
    assert.match(await pendingSubject.innerText(),/호가 수집 2026-09-29/);
    const pendingEvidence=await page.locator('#v2ReportBody .v2-report-evidence').textContent();
    assert.match(pendingEvidence,/단지 등급 · 새 지역 신호 대기 중/);
    assert.doesNotMatch(pendingEvidence,/지역 신호 판단 보류|단지 참고 신호 · 매수/);
    for (const [key,word] of [['stale-report','현재 호가를 먼저 확인'],['conflict-report','원천별 호가가 달라'],['thin-report','거래가 부족']]) {
      await page.evaluate(key=>SignalV2.openListing('일반매물:'+key),key);
      assert.match(await page.locator('#lrPrice').textContent(),new RegExp(word));
      if (key !== 'thin-report') assert.equal(await page.locator('.lr-asking-history').count(),0);
      assert.equal(await page.locator('.lr-price-chart').count(),0);
      assert.doesNotMatch(await page.locator('#lrPrice').textContent(),/3.8% 낮아요/);
      if(key!=='thin-report') assert.equal(await page.locator('.lr-finance').count(),0);
      if(key!=='thin-report') {
        assert.equal(await page.locator('#v2Funds').count(),0);
        assert.equal(await page.locator('#lrBudget .tx-costs').count(),0);
        assert.doesNotMatch(await page.locator('#lrBudget').textContent(),/예산 안에 들어와요/);
      }
    }
    await page.evaluate(()=>SignalV2.openListing('일반매물:sparse'));
    assert.match(await page.locator('#lrPrice').innerText(),/4억 4,000만원 ~ 5억 6,000만원[\s\S]*범위 안[\s\S]*매물 지번이 없어/);
    assert.doesNotMatch(await page.locator('#lrPrice').innerText(),/실거래 중앙값|% 낮아요/);
    await page.locator('#lrPrice .lr-adjustment summary').click();
    assert.match(await page.locator('#lrPrice').innerText(),/2026-09-28[\s\S]*위아래 12%/);
    assert.equal(await page.locator('#lrPrice').evaluate(el=>el.scrollWidth<=el.clientWidth+1),true);
    await page.evaluate(()=>SignalV2.openListing('일반매물:adjusted'));
    assert.match(await page.locator('#lrPrice').innerText(),/실거래 기반 추정가보다 9.1% 낮아요/);
    assert.match(await page.locator('#lrPrice').innerText(),/층 차이와 지역 가격 변화/);
    assert.doesNotMatch(await page.locator('#lrPrice').innerText(),/실거래 중앙값|거래가 부족해요|보정 참고가/);
    await page.locator('#lrPrice .lr-adjustment summary').click();
    assert.match(await page.locator('#lrPrice').innerText(),/4층 기준[\s\S]*2026-09-28[\s\S]*급매 판정과 가격 차이 순위에서 제외/);
    assert.equal(await page.locator('#lrPrice').evaluate(el=>el.scrollWidth<=el.clientWidth+1),true);
    await page.evaluate(()=>SignalV2.openListing('일반매물:above-report'));
    assert.match(await page.locator('#lrBudget').textContent(),/상한보다 2,000만원 높습니다/);
    await page.keyboard.press('Escape');
    assert.equal(await page.locator('#v2ReportDlg').evaluate(el=>el.open),false);
    const nickCallsBeforeLegacyReport=nickPayloads.length;
    await page.evaluate(()=>openListingReport('일반매물:synthetic-hb-1'));
    await page.locator('#advReport').getByText('한방테스트단지',{exact:true}).waitFor();
    await page.getByText('동일 면적 거래 3건',{exact:false}).waitFor();
    await page.getByText('살 수 있는 가격보다 비쌈',{exact:false}).waitFor();
    assert.equal(calls.includes('/api/listing-kapt'),false);
    await page.locator('#advReport details[data-analysis="complex"] > summary').click();
    await page.getByRole('button',{name:'K-APT 세대수·시공사·주차 확인'}).click();
    await page.getByText('등록 주차면 150면',{exact:false}).waitFor();
    assert.equal(calls.filter(x=>x==='/api/listing-kapt').length,1);
    assert.equal(await page.locator('#advReport details[data-analysis="amenities"]').getAttribute('open'),null);
    await page.locator('#advReport details[data-analysis="discovery"] > summary').click();
    await page.getByRole('button',{name:'비슷한 매물·관련 뉴스 보기'}).click();
    await page.getByText('사업 단계 미확인',{exact:false}).waitFor();
    assert.equal(calls.includes('/api/listing-discovery/commute'),false);
    await page.getByRole('button',{name:'내 직장까지 통근 비교'}).click();
    await page.getByText('선택 매물보다 8분 짧음',{exact:false}).waitFor();
    await page.getByText('두번째테스트단지',{exact:false}).first().waitFor();
    await page.getByText('테스트초',{exact:false}).waitFor();
    await page.getByText('테스트역 ·',{exact:false}).first().waitFor();
    await page.evaluate(()=>{
      _ms.hbMap={map:{once(_event,fn){window.__pickEntrance=fn;},off(){},setView(){},invalidateSize(){}}};
    });
    await page.getByRole('button',{name:'지도에서 출입구 후보 지정'}).click();
    assert.equal(await page.locator('#advPanel').evaluate(el=>el.style.display),'none');
    assert.equal(await page.locator('#analysisPickCancel').evaluate(el=>el.style.display),'block');
    page.once('dialog',dlg=>dlg.accept());
    await page.evaluate(()=>window.__pickEntrance({latlng:{lat:37.6505,lng:127.0705}}));
    await page.getByText('내가 지도에서 지정한 출입구 후보 기준입니다.',{exact:false}).waitFor();
    assert.equal(await page.locator('#advPanel').evaluate(el=>el.style.display),'flex');
    assert.equal(await page.locator('#analysisPickCancel').evaluate(el=>el.style.display),'none');
    await page.getByRole('button',{name:'내 지정 지우기'}).click();
    await page.getByRole('button',{name:'지도에서 출입구 후보 지정',exact:true}).waitFor();
    assert.equal(await page.locator('#advPanel').evaluate(el=>el.classList.contains('adv-report-mode')),true);
    assert.equal(nickPayloads.length,nickCallsBeforeLegacyReport);
    assert.equal(await page.locator('#advFab,#advChatTab,#advInput,#advSendBtn').count(),0);
    await page.getByRole('button',{name:'＋ 비교함 담기'}).click();
    await page.evaluate(()=>openListingReport('일반매물:synthetic-hb-2'));
    await page.getByText('두번째테스트단지',{exact:true}).last().waitFor();
    assert.equal(nickPayloads.length,nickCallsBeforeLegacyReport);
    await page.getByRole('button',{name:'＋ 비교함 담기'}).click();
    await page.getByRole('button',{name:'선택 매물 비교 2/3'}).click();
    await page.getByText('같은 면적 국토부 실거래',{exact:false}).waitFor();
    assert.equal(await page.locator('#listingCompareBody thead th').count(),3);
    await page.locator('#listingCompareDlg').getByRole('button',{name:'교통·학교 차이 확인'}).click();
    await page.locator('#listingCompareLocation').getByText('통학구역 후보 테스트초',{exact:false}).first().waitFor();
    await page.locator('#listingCompareDlg').getByRole('button',{name:'이 비교 리포트 저장'}).click();
    await page.locator('#listingCompareSaveStatus').getByText(/저장했습니다/).waitFor();
    assert.equal(calls.filter(x=>x==='/api/v2/comparisons').length,1);
    await page.locator('#listingCompareDlg').getByRole('button',{name:'저장본 보기'}).click();
    await page.locator('#v2ReportBody').getByRole('button',{name:'당시 리포트 보기'}).click();
    await page.locator('#v2ReportBody').getByText(/저장 당시 · 2개 매물 비교/).waitFor();
    assert.match(await page.locator('#v2ReportBody').textContent(),/현재 호가·판매 여부/);
    await page.locator('#v2ReportDlg').getByRole('button',{name:'리포트 닫기'}).click();
    await page.evaluate(()=>listingCompareOpen());
    assert.equal(await page.locator('#listingCompareDlg').getByRole('button',{name:/닉에게|Nick/}).count(),0);
    assert.equal(nickPayloads.length,0);
    assert(eventPayloads.some(x=>x.name==='listing_analysis_ready'));
    assert(eventPayloads.some(x=>x.name==='listing_evidence_open'&&x.props.section==='complex'));
    assert(eventPayloads.some(x=>x.name==='listing_commute_compare'));
    assert(eventPayloads.some(x=>x.name==='listing_compare_open'));
    assert(!JSON.stringify(eventPayloads).includes('synthetic-hb-1'));
    await page.evaluate(()=>{
      document.querySelectorAll('dialog[open]').forEach(dialog=>dialog.close());
      renderAlerts({region_events:[{subject_type:'region',subject_key:'kb:1114000000',
        kind:'region_evidence',created_at:1780000000,seen:false,
        payload:{region:'테스트구<img src=x onerror=alert(1)>',region_id:'kb:1114000000',asof:'2026-09-28',
          old_grade:'매수',new_grade:'관망',changed_reasons:[{label:'전세수급 압력'}]}},
        {subject_type:'region',subject_key:'kb:1114000000',kind:'region_evidence',
          created_at:1780000001,seen:true,
          payload:{region:'테스트구',region_id:'kb:1114000000',asof:'2026-09-28',old_grade:'매수',
            new_grade:'관망',changed_reasons:[{label:'전세수급 압력'}]}}],
        watch_events:[{subject_type:'listing',subject_key:'청약:123',
          kind:'presale_deadline',created_at:1780000000,seen:false,
          payload:{name:'테스트 청약',region:'테스트구',date:'2026-10-04',status:'접수중'}},
        {subject_type:'listing',subject_key:'일반매물:synthetic-hb-1',
        kind:'listing_price',created_at:1780000000,seen:false,
        payload:{name:'<img src=x onerror=alert(1)>',region:'테스트구',old_price:50000,new_price:47000}}],
        timing:[],nbhd:[],changes:[],digest:[],unread:1,prefs:{listing_price:true,new_alternative:true}});
      document.getElementById('alertsDlg').showModal();
    });
    assert.match(await page.locator('#alertsBody').textContent(),/확인된 호가 5억원 → 4억 7,000만원/);
    assert.match(await page.locator('#alertsBody').textContent(),/다음 일정 · 2026-10-04 \(당일 알림\)/);
    assert.equal(await page.locator('#alertsBody button[data-ps-key][aria-description="청약 일정 목록 보기"]').count(),1);
    assert.equal(await page.locator('#alertFeed .alert-date').count(),1);
    assert.equal(await page.locator('#alertFeed').getByText(/발행 당시 신호입니다/).count(),1);
    assert.equal(await page.locator('[data-alert-region] .alert-new').count(),1);
    assert.equal(await page.locator('#alertsBody img').count(),0);
    await page.evaluate(()=>{
      window._signalAppReady=false;
      allSignals=[{region:'테스트구',region_id:'kb:1114000000',group:'서울',
        signal:'BUY',display_signal:'BUY',assessment_status:'ready',급지:'B',
        전세수급:180,매수우위지수:68}];
    });
    await page.locator('#alertsBody [data-alert-region="테스트구"]').click();
    await page.locator('#signalSummary').getByText(/세 조건 중 2개 충족/).waitFor();
    await page.evaluate(()=>document.getElementById('alertsDlg').showModal());
    await page.locator('#alertsBody [data-alert-listing]').click();
    await page.locator('#v2ReportBody').getByText('한방테스트단지',{exact:false}).waitFor();
    await page.locator('#v2ReportDlg').getByRole('button',{name:'리포트 닫기'}).click();
    const held=await page.evaluate(()=>{
      const row={region:'테스트구',region_id:'kb:1234500000',signal:'BUY',display_signal:'HELD',assessment_status:'held',group:'서울'};
      const label=displaySignal(row);
      return {label,badge:badge(label),style:_choStyle('signal','테스트구',{},null,{테스트구:row},'12345'),
        tip:_choTip('signal','테스트구',{},null,{테스트구:row},'12345'),
        otherStyle:_choStyle('signal','테스트구',{},null,{테스트구:row},'28110'),
        otherTip:_choTip('signal','테스트구',{},null,{테스트구:row},'28110')};
    });
    assert.equal(held.label,'HELD');
    assert.match(held.badge,/판단 보류/);
    assert.equal(held.style.fillColor,'#5f6875');
    assert.match(held.tip,/판단 보류/);
    assert.equal(held.otherStyle.fillColor,'#e2e8f0');
    assert.match(held.otherTip,/자료 없음/);
    const complexHeld=await page.evaluate(()=>_cxSigBanner({등급:'HELD',점수:null,판정상태:'held',주의:'지역 판정 보류'}));
    assert.match(complexHeld,/판단 보류/);
    assert.match(complexHeld,/지역 판정 보류/);
    assert.doesNotMatch(complexHeld,/null|undefined|지역 <b/);
    const guarded=await page.evaluate(()=>{
      allSignals=[{region:'테스트구',signal:'BUY',display_signal:'BUY',assessment_status:'held'}];
      _mtBuyOnly=true;
      const result={badge:safeMarketSignal('테스트구'),buyOnlyPass:_mtPass('테스트구'),
        unknown:displaySignal({region:'미확인구',signal:'STRONG_BUY'})};
      _mtBuyOnly=false;
      return result;
    });
    assert.deepEqual(guarded,{badge:'HELD',buyOnlyPass:false,unknown:'HELD'});
    await page.evaluate(()=>renderList());
    assert.match(await page.locator('#list').textContent(),/모두 판단 보류 · 수급 참고 순/);
    await page.evaluate(()=>{
      document.getElementById('search').value='';
      document.getElementById('groupFilter').value='';
      _filtersOpen=false; _otherSignalRegionsExpanded=false;
      _favs=new Set(['region:노원구']);
      _favRegionKeyByName=new Map([['노원구','kb:1135000000']]);
      allSignals=[
        {region:'노원구',group:'서울',region_id:'kb:1135000000',display_signal:'BUY',assessment_status:'ready'},
        {region:'강북구',group:'서울',region_id:'kb:1130500000',display_signal:'STRONG_BUY',assessment_status:'ready'},
      ];
      renderList();
    });
    assert.equal(await page.locator('#list details.signal-others').count(),1);
    assert.equal(await page.locator('#list details.signal-others').getAttribute('open'),null);
    assert.match(await page.locator('#list details.signal-others summary').textContent(),/그 밖의 지역 1곳/);
    await page.evaluate(()=>document.querySelector('#list details.signal-others summary').click());
    await page.waitForFunction(()=>_otherSignalRegionsExpanded);
    await page.evaluate(()=>renderList());
    assert.equal(await page.locator('#list details.signal-others').getAttribute('open'),'');
    await page.evaluate(()=>{ document.getElementById('search').value='없는지역'; renderList(); });
    assert.match(await page.locator('#list').textContent(),/조건에 맞는 지역이 없습니다/);
    await page.evaluate(()=>{
      document.getElementById('search').value='';
      document.getElementById('advPanel').style.display='none';
      document.querySelectorAll('dialog[open]').forEach(dialog=>dialog.close());
      meta={last_date:'2026-09-28',zones:{jeonse_supply:[],buyer_idx_strong:70,buyer_demand_buy:20}};
      allSignals=[{region:'테스트구',region_id:'kb:1114000000',group:'서울',signal:'BUY',display_signal:'BUY',assessment_status:'ready',급지:'B',전세수급:180,매수우위지수:68}];
      switchTab('signal'); renderList(); selectRegion('테스트구');
    });
    await page.locator('#signalFlow .flow-rows').waitFor();
    assert.ok(await page.locator('#signalPanelTrend').evaluate(panel=>{
      const bounds=id=>panel.querySelector(id).getBoundingClientRect();
      return bounds('#signalSummary').bottom<=bounds('#chart').top && bounds('#chart').bottom<=bounds('#signalFlow').top+1;
    }),'show summary and price chart before the extended market flow');
    assert.match(await page.locator('#signalFlow').textContent(),/현재 시장하락폭 축소.*상승 확인 중 · 2\/4회.*조기 변화상승.*1.25배/);
    assert.match(await page.locator('#signalFlow .tier-grid').textContent(),/서울 25구테스트구 · 하.*수도권 전체테스트구 · 중상/);
    await page.locator('#signalFlow button').click();
    await page.locator('#cycleNow .tier-selected').first().waitFor();
    assert.deepEqual(await page.locator('#cycleNow .tier-selected span').allTextContents(),['하','중상']);
    await page.locator('#cycleNow').getByText(/테스트구 · 가격 하락폭 축소/).waitFor();
    assert.equal(await page.locator('#cycleRegion').inputValue(),'테스트구');
    await page.keyboard.press('Escape');
    await page.evaluate(async()=>{
      const host=document.getElementById('signalFlow');
      await showRegionFlow(host,{region:'테스트구',region_id:'kb:1111000000'});
    });
    assert.doesNotMatch(await page.locator('#signalFlow').textContent(),/하락폭 축소|1.25배|복합 경고/);
    await page.evaluate(async()=>{
      const host=document.getElementById('signalFlow');
      const saved=requestFlow;
      let resolve;
      try {
        requestFlow=r=>r==='지연구'?new Promise(done=>resolve=done):saved(r);
        const delayed=showRegionFlow(host,{region:'지연구',region_id:'kb:1111000000'});
        await showRegionFlow(host,allSignals[0]);
        resolve({region:'지연구',status:'held'});
        await delayed;
      }finally{requestFlow=saved;}
    });
    assert.match(await page.locator('#signalFlow').textContent(),/조기 변화상승/);
    const noVolume=await page.evaluate(async()=>{
      const host=document.createElement('div');
      host.innerHTML=flowRows({...await requestFlow('테스트구'),volume:null});
      return host.textContent;
    });
    assert.match(noVolume,/거래량미확인가격만으로 4회 확인/);
    assert.doesNotMatch(noVolume,/배|위축|활발/);
    await page.locator('#signalSummary').getByText(/세 조건 중 2개 충족/).waitFor();
    assert.equal(await page.locator('.signal-evidence-details').getAttribute('open'),null);
    assert.equal(await page.locator('#v2IssuedHistory').getAttribute('open'),null);
    await page.locator('#v2IssuedHistory > summary').click();
    await page.locator('#v2IssuedHistoryBody').getByText(/같은 관측일의 원천 수정/).waitFor();
    assert.match(await page.locator('#v2IssuedHistoryBody').textContent(),/발행 2026-09-29 10:30 KST.*KB 2026-09-28/);
    assert.match(await page.locator('#v2IssuedHistoryBody').textContent(),/과거 판정은 현재 신호나 미래 가격 예측이 아닙니다/);
    assert.equal(await page.locator('#v2IssuedHistoryBody img').count(),0);
    await page.locator('#v2IssuedHistory > summary').click();
    assert.equal(await page.locator('.signal-evidence-details .v2-row').first().isVisible(),false);
    await page.locator('#trendScope').getByText(/가격은 테스트구 기준.*강북14개구 공통/).waitFor();
    assert.match(await page.locator('#trendSample').textContent(),/2026-09-28.*전세수급지수 180.*매매가격지수 106/);
    const trendOrder=await page.evaluate(()=>['signalSummary','chart','haesolPanel'].map(id=>document.getElementById(id).getBoundingClientRect().top));
    assert(trendOrder[0]<trendOrder[1] && trendOrder[1]<trendOrder[2]);
    for (const months of [6,12,36]){
      await page.locator('#trendPeriod [data-months="'+months+'"]').click();
      assert.equal(await page.locator('#trendPeriod [aria-pressed=true]').getAttribute('data-months'),String(months));
    }
    assert.equal(await page.locator('.signal-assessment-highlight').count(),2);
    assert.match(await page.locator('.signal-assessment-highlights').textContent(),/전세수급/);
    assert.match(await page.locator('.signal-assessment-highlights').textContent(),/최근 4주 매매 흐름/);
    assert.match(await page.locator('#signalSummary').textContent(),/강북14개구.*테스트구 자체의 최근 4주 매매 흐름/);
    assert.match(await page.locator('#signalSummary .v2-report-lead').textContent(),/세 조건 중 2개 충족/);
    assert.match(await page.locator('.signal-evidence-details').textContent(),/3개를 충족하면 강력매수, 2개를 충족하면 매수/);
    assert.match(await page.locator('.signal-assessment-highlights').textContent(),/이전 66/);
    const mobileCard=await page.locator('.signal-assessment').boundingBox();
    const mobilePanel=await page.locator('#haesolPanel').evaluate(el=>({width:el.clientWidth,scrollWidth:el.scrollWidth}));
    assert(mobileCard.width<=mobilePanel.width);
    assert(mobilePanel.scrollWidth<=mobilePanel.width);
    await page.setViewportSize({width:1280,height:900});
    const desktopCard=await page.locator('.signal-assessment').boundingBox();
    const desktopColumns=await page.locator('.signal-assessment-highlights').evaluate(el=>getComputedStyle(el).gridTemplateColumns.split(' ').length);
    assert(desktopCard.width>800);
    assert.equal(desktopColumns,2);
    await page.setViewportSize({width:360,height:800});
    await page.setViewportSize({width:180,height:800});
    const zoomCard=await page.locator('.signal-assessment').evaluate(el=>({width:el.clientWidth,scrollWidth:el.scrollWidth}));
    const zoomPanel=await page.locator('#haesolPanel').evaluate(el=>({width:el.clientWidth,scrollWidth:el.scrollWidth}));
    assert(zoomCard.scrollWidth<=zoomCard.width,`200% reflow summary card overflows: ${JSON.stringify(zoomCard)}`);
    assert(zoomPanel.scrollWidth<=zoomPanel.width,`200% reflow signal summary panel overflows: ${JSON.stringify(zoomPanel)}`);
    await page.setViewportSize({width:360,height:800});
    await page.locator('.signal-evidence-details > summary').click();
    assert.match(await page.locator('#haesolPanel').textContent(),/이전 발행 66/);
    const explanationCallsBeforeRegion=explanationPayloads.length;
    await page.locator('#v2RegionCounter').click();
    await page.locator('#v2RegionExplanation').getByText(/현재 판정에 반대되는 근거/).waitFor();
    assert.match(await page.locator('#v2RegionExplanation').textContent(),/검증된 추가 설명 대신 현재 리포트의 근거만 정리/);
    assert.equal(explanationPayloads.length,explanationCallsBeforeRegion+1);
    assert.deepEqual(explanationPayloads.at(-1),{type:'region',key:'kb:1114000000',mode:'counterevidence'});
    await page.locator('.signal-evidence-details').getByText('이 판정 보관하기').click();
    await page.locator('#v2RegionSave').click();
    await page.locator('#v2RegionSaveStatus').getByText(/저장했습니다/).waitFor();
    await page.locator('#v2RegionSaved').click();
    await page.locator('#v2ReportBody').getByRole('button',{name:'당시 리포트 보기'}).click();
    await page.locator('#v2ReportBody').getByText(/저장 당시 · 테스트구/).waitFor();
    assert.match(await page.locator('#v2ReportBody').textContent(),/현재 시그널·자료 신선도/);
    await page.locator('#v2ReportDlg').getByRole('button',{name:'리포트 닫기'}).click();
    regionReportFailures=1;
    await page.evaluate(()=>SignalV2.paintRegion('테스트구','kb:1114000000'));
    await page.locator('#v2RegionRetry').waitFor();
    assert.match(await page.locator('#haesolPanel').textContent(),/등급만으로 매수 판단하지 마세요/);
    assert.doesNotMatch(await page.locator('#haesolPanel').textContent(),/판정 근거를 확인하고 있습니다/);
    await page.locator('#v2RegionRetry').focus();
    await page.keyboard.press('Enter');
    await page.locator('.signal-assessment').waitFor();
    await page.evaluate(async()=>{
      const original=window.fetch;
      const report=await (await original('/api/v2/regions/kb:1114000000/report')).json();
      const region_id=report.subject.region_id;
      report.last_published={grade:'BUY',assessment_id:'issued',asof:report.asof,region_id};
      report.unknowns=['source_stale'];
      Object.assign(report.assessment,{region_id,risk_flags:report.unknowns,assessment_status:'held',
        display_grade:'판단 보류',summary:'기준일 경과'});
      window.fetch=()=>Promise.resolve(new Response(JSON.stringify(report)));
      try{await SignalV2.paintRegion('테스트구',region_id);}
      finally{window.fetch=original;}
    });
    assert.match(await page.locator('#signalSummary').textContent(),/직전 신호 · 매수 · 세 조건 중 2개 충족/);
    assert.doesNotMatch(await page.locator('#haesolPanel').textContent(),/판단 보류 이유|기존 규칙 산출값/);
    await page.evaluate(async()=>{
      const original=window.fetch;
      const held={type:'region',asof:'2026-09-28',subject:{region:'테스트구',region_id:'kb:1114000000'},
        assessment:{assessment_status:'held',raw_grade:'BUY',
          summary:'행정구역 개편 전 자료라 현재 판정을 보류합니다.',scope_note:'인천 권역 자료',
          change:{type:'method_change',changed_reasons:[]},reasons:[{reason_id:'jeonse_pressure',label:'전세수급 압력',value:183.9,
            threshold:170,unit:'지수',role:'driver',passing:true,source_region:'인천'}]},
        positive:[{reason_id:'jeonse_pressure',label:'전세수급 압력',value:183.9,
          threshold:170,unit:'지수',role:'driver',passing:true}],cautions:[],
        unknowns:['sale_weeks_incomplete','region_boundary_obsolete','__proto__']};
      window.fetch=(input,...args)=>String(input).startsWith('/api/v2/regions/')
        ? Promise.resolve(new Response(JSON.stringify(held),{status:200,headers:{'Content-Type':'application/json'}}))
        : original(input,...args);
      try{await SignalV2.paintRegion('테스트구','kb:1114000000');}
      finally{window.fetch=original;}
    });
    const heldHero=await page.locator('.signal-assessment-highlights').textContent();
    assert.equal(await page.locator('#signalSummary').textContent(),'');
    assert.equal(await page.locator('#haesolPanel.after-chart').count(),0);
    assert.match(heldHero,/판단 보류 이유/);
    assert.match(heldHero,/최근 주간 가격 4주가 이어지지 않습니다/);
    assert.match(heldHero,/행정구역 개편 전 자료라 현재 지역의 매수·매도 판정에 사용할 수 없습니다/);
    assert.match(heldHero,/그 밖의 사유 1건/);
    assert.doesNotMatch(heldHero,/전세수급 압력|미확인 자료/);
    for(const width of [180,360]){
      await page.setViewportSize({width,height:800});
      const heldWidth=await page.locator('.signal-assessment').evaluate(el=>({scroll:el.scrollWidth,client:el.clientWidth}));
      assert(heldWidth.scroll<=heldWidth.client,`held summary overflows at ${width}px: ${JSON.stringify(heldWidth)}`);
    }
    await page.locator('.signal-evidence-details > summary').click();
    const heldReason=await page.locator('.signal-evidence-details').textContent();
    assert.match(heldReason,/행정구역 개편 전 자료라 현재 지역의 매수·매도 판정에 사용할 수 없습니다/);
    assert.match(heldReason,/기본 규칙의 세 조건 · 현재 판정 아님/);
    assert.match(heldReason,/전세수급/);
    assert.match(heldReason,/확인되지 않은 보류 사유가 있습니다/);
    assert.doesNotMatch(heldReason,/region_boundary_obsolete|__proto__|\[object Object\]/);
    await page.locator('.signal-evidence-details').getByText('기존 규칙 산출값').click();
    assert.match(await page.locator('.signal-evidence-details').textContent(),/매수 · 검증되지 않아 현재 판정으로 쓰지 않습니다/);
    assert.doesNotMatch(await page.locator('.signal-evidence-details').textContent(),/\bBUY\b/);
    await page.evaluate(()=>SignalV2.paintRegion('테스트구','kb:1114000000'));
    await page.locator('.signal-assessment').waitFor();
    seriesFailures=1;
    await page.evaluate(()=>{_signalTrendRegion=null;_lastM=null;loadSignalTrend('테스트구');});
    await page.getByRole('button',{name:'추세 다시 확인'}).waitFor();
    assert.match(await page.locator('#signalTrendStatus').textContent(),/등급만으로 판단하지 말고/);
    await page.getByRole('button',{name:'추세 다시 확인'}).focus();
    await page.keyboard.press('Enter');
    await page.waitForFunction(()=>document.getElementById('signalTrendStatus').textContent==='');
    const priorPageErrors=errors.length;
    await page.evaluate(()=>{loadSignalTrend('테스트구');_lastM=null;++_signalTrendGen;});
    await page.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));
    assert.equal(errors.length,priorPageErrors,'cancelled cached redraw must not read cleared metrics');
    await page.evaluate(()=>loadSignalTrend('테스트구'));
    await page.waitForFunction(()=>document.getElementById('signalTrendStatus').textContent==='');
    assert(calls.some(x=>decodeURIComponent(x)==='/api/v2/regions/kb:1114000000/report'));
    assert.equal(await page.locator('#signalPanelTrend').isVisible(),true);
    assert.equal(await page.locator('#signalPanelMap').count(),0);
    assert.equal(await page.getByRole('tab',{name:'급지 지도'}).count(),0);
    assert.equal(await page.locator('.signal-assessment').count(),1);
    assert.equal(await page.locator('.signal-evidence-details').getAttribute('open'),null);
    assert.equal(await page.locator('#haesolPanel').evaluate(el=>getComputedStyle(el).maxHeight),'none');
    assert.equal(calls.some(x=>decodeURIComponent(x)==='/api/series/테스트구'),true);
    assert.equal(await page.locator('#signalSide').evaluate(el=>el.inert),true);
    assert.equal(await page.locator('#sideOpenToggle').isVisible(),true);
    assert.equal(await page.locator('#sideOpenToggle').getAttribute('aria-expanded'),'false');
    await page.locator('#sideOpenToggle').click();
    assert.equal(await page.locator('#signalSide').evaluate(el=>el.inert),false);
    assert.equal(await page.locator('#sideToggle').getAttribute('aria-expanded'),'true');
    await page.keyboard.press('Escape');
    assert.equal(await page.locator('#signalSide').evaluate(el=>el.inert),true);
    await page.locator('#sideOpenToggle').click();
    await page.locator('#signalSide #list .row').first().click();
    assert.equal(await page.locator('#signalSide').evaluate(el=>el.inert),true);
    assert.equal(await page.locator('#sigbadge').evaluate(el=>el===document.activeElement),true);
    const seriesCountBeforeTab=calls.filter(x=>decodeURIComponent(x)==='/api/series/테스트구').length;
    await page.evaluate(()=>setSignalView('trend'));
    await page.waitForFunction(()=>document.getElementById('signalTrendStatus').textContent==='');
    assert.equal(calls.filter(x=>decodeURIComponent(x)==='/api/series/테스트구').length,seriesCountBeforeTab);
    await page.locator('.signal-evidence-details > summary').click();
    assert.match(await page.locator('#haesolPanel').textContent(),/이전 발행 66/);
    await page.setViewportSize({width:1280,height:800});
    assert.equal(await page.locator('#signalSide').isVisible(),true);
    await page.waitForFunction(()=>!document.getElementById('signalSide').inert);
    const regionAction=page.locator('#signalSide #list .row-select').first();
    assert.equal(await regionAction.getAttribute('type'),'button');
    assert.equal(await regionAction.locator('.fav').count(),0,'favorite action stays separate from region selection');
    await page.evaluate(()=>{_filtersOpen=false;document.getElementById('filterPanel').style.display='none';updateFilterToggleLabel();});
    await page.locator('#filterToggle').focus();
    await page.keyboard.press('Tab');
    assert.equal(await regionAction.evaluate(el=>el===document.activeElement),true,
      'Tab from the filter reaches region selection before the favorite button');
    await page.keyboard.press('Enter');
    assert.equal(await page.locator('#sigbadge').evaluate(el=>el===document.activeElement),true,
      'keyboard region selection moves focus to the new report heading');
    await page.evaluate(()=>renderFilters());
    await page.locator('#filterToggle').click();
    assert.equal(await page.locator('#filterToggle').getAttribute('aria-expanded'),'true');
    const buyChip=page.locator('#filters button[data-signal="BUY"]');
    const beforeChip=await buyChip.getAttribute('aria-pressed');
    await buyChip.focus();
    await page.keyboard.press('Space');
    assert.notEqual(await buyChip.getAttribute('aria-pressed'),beforeChip);
    assert.equal(await buyChip.evaluate(el=>el===document.activeElement),true,
      'keyboard focus remains on the recreated filter button');
    await page.keyboard.press('Space');
    assert.equal(await buyChip.getAttribute('aria-pressed'),beforeChip);
    await page.locator('#filterToggle').click();
    assert.equal(await page.locator('#filterToggle').getAttribute('aria-expanded'),'false');
    await page.evaluate(()=>SignalV2.openListing('일반매물:synthetic-hb-1'));
    await page.locator('#v2ReportBody .v2-field-link').first().waitFor();
    const desktopReport=await page.locator('#v2ReportDlg').evaluate(el=>({left:el.getBoundingClientRect().left,
      right:el.getBoundingClientRect().right,modal:el.matches(':modal')}));
    assert.equal(desktopReport.modal,false);
    assert.equal(desktopReport.left,0);
    assert(desktopReport.right<640,`map side should remain visible: ${JSON.stringify(desktopReport)}`);
    await page.locator('#v2ReportDlg').getByRole('button',{name:'리포트 닫기'}).click();
    await page.setViewportSize({width:390,height:800});
    await page.waitForFunction(()=>document.getElementById('signalSide').inert);
    assert((await page.evaluate(()=>document.documentElement.scrollWidth))<=390);
    assert((await page.locator('#signalPanelTrend').evaluate(el=>el.getBoundingClientRect().bottom))<=801);
    await page.setViewportSize({width:360,height:800});
    await page.waitForFunction(()=>document.getElementById('signalSide').inert);
    assert.equal(await page.locator('#signalSide').evaluate(el=>el.inert),true);
    assert((await page.locator('#signalPanelTrend').evaluate(el=>el.getBoundingClientRect().bottom))<=801);
    const reportWidth=await page.evaluate(()=>document.documentElement.scrollWidth);
    assert(reportWidth<=360,`analysis panel overflows mobile viewport: ${reportWidth}`);
    await page.evaluate(()=>{_listingCompareSave([]);SignalV2.openDiscovery('테스트구');});
    assert.equal(await page.locator('#v2DiscoverCompare').isVisible(),false);
    assert.equal(await page.locator('#v2DiscoverExtra').evaluate(el=>el.open),false);
    assert.equal(await page.locator('#v2DiscoverForm [name=min_area_m2]').isVisible(),false);
    await page.waitForFunction(()=>document.querySelector('#v2DiscoverForm [name=region_code]')?.value==='11140');
    await page.locator('#v2RegionAdd').click();
    await page.locator('#v2DiscoverForm [name=region_code]').selectOption('28125');
    const maxPriceInput=page.locator('#v2DiscoverForm [name=max_price_manwon]');
    await maxPriceInput.fill('60000');
    assert.equal(await maxPriceInput.evaluate(el=>el.checkValidity()),true,'the example price must satisfy native validation');
    await page.locator('#v2DiscoverForm').getByRole('button',{name:'후보 찾기'}).focus();
    await page.keyboard.press('Enter');
    await page.waitForFunction(()=>document.getElementById('v2DiscoverResults').textContent.includes('첫번째 후보'));
    assert.equal(discoveryPayloads.at(-1).max_price_manwon,60000);
    assert.deepEqual(discoveryPayloads.at(-1).prefer_region_code,['11140','28125']);
    await page.getByRole('button',{name:'서울 · 테스트구 선택 해제'}).click();
    await page.locator('#v2DiscoverForm [name=region_code]').selectOption('11140');
    await maxPriceInput.fill('');
    await page.locator('#v2DiscoverForm').getByRole('button',{name:'후보 찾기'}).click();
    assert.equal(discoveryPayloads.at(-1).prefer_region_code,'11140');
    await page.getByText('첫번째 후보').waitFor();
    assert.match(await page.locator('#v2DiscoverResults').textContent(),/일부 원천이 실패·제한/);
    assert.equal(await page.locator('#v2DiscoverResults [data-v2-card]').count(),1);
    assert.match(await page.locator('#v2DiscoverResults [data-v2-card]').first().textContent(),/전용 59㎡ · 방 3개/);
    assert.match(await page.locator('#v2DiscoverResults [data-v2-card]').first().textContent(),/조건 부합 근거/);
    assert.equal(await page.locator('#v2DiscoverResults [data-v2-listing]').first().evaluate(el=>el.classList.contains('primary')),true);
    const firstWatch=page.locator('#v2DiscoverResults [data-watch-key="일반매물:synthetic-1"]');
    await firstWatch.click();
    await page.waitForFunction(()=>document.querySelector('#v2DiscoverResults [data-watch-key="일반매물:synthetic-1"]')?.getAttribute('aria-pressed')==='true');
    assert(watched.has('일반매물:synthetic-1'));
    await page.locator('#v2DiscoverResults [data-v2-next]').click();
    await page.getByText('두번째 후보').waitFor();
    assert.equal(await page.locator('#v2DiscoverResults [data-v2-card]').count(),2);
    assert.equal(await page.locator('#v2DiscoverResults [data-v2-next]').count(),0);
    await page.locator('#v2DiscoverResults [data-v2-compare="일반매물:synthetic-1"]').click();
    assert.equal(await page.locator('#v2DiscoverCompare').isVisible(),false);
    await page.locator('#v2DiscoverResults [data-v2-compare="일반매물:synthetic-2"]').click();
    const discoverCompare=page.getByRole('button',{name:'선택 매물 2개 비교하기'});
    await discoverCompare.waitFor();
    await discoverCompare.click();
    await page.getByText('같은 면적 국토부 실거래',{exact:false}).waitFor();
    assert.equal(await page.locator('#listingCompareBody thead th').count(),3);
    assert.equal(await page.locator('#v2DiscoverDlg').evaluate(el=>el.open),true);
    assert.equal(await page.locator('#v2DiscoverResults [data-v2-card]').count(),2);
    await page.locator('#listingCompareDlg').getByRole('button',{name:'비교 닫기'}).click();
    assert.equal(await page.locator('#v2DiscoverDlg').evaluate(el=>el.open),true);
    assert.equal(await page.locator('#v2DiscoverResults [data-v2-card]').count(),2);
    assert.equal(await page.locator('#v2DiscoverCompare').isVisible(),true);
    await discoverCompare.click();
    await page.keyboard.press('Escape');
    assert.equal(await page.locator('#listingCompareDlg').evaluate(el=>el.open),false);
    assert.equal(await page.locator('#v2DiscoverDlg').evaluate(el=>el.open),true);
    assert.equal(await page.locator('#v2DiscoverResults [data-v2-card]').count(),2);
    await page.locator('#v2DiscoverForm').getByRole('button',{name:'후보 찾기'}).click();
    await page.getByText('첫번째 후보').waitFor();
    await page.locator('#v2DiscoverResults [data-v2-listing="일반매물:synthetic-1"]').click();
    await page.locator('#v2ReportBody').getByText('관심 기록·비교·리포트 저장',{exact:true}).click();
    const reportWatch=page.locator('#v2ReportBody [data-watch-key="일반매물:synthetic-1"]');
    await reportWatch.waitFor();
    assert.equal(await reportWatch.getAttribute('aria-pressed'),'true');
    await reportWatch.click();
    await page.waitForFunction(()=>document.querySelector('#v2ReportBody [data-watch-key="일반매물:synthetic-1"]')?.getAttribute('aria-pressed')==='false');
    assert.equal(watched.has('일반매물:synthetic-1'),false);
    await page.setViewportSize({width:180,height:800});
    const reportTopWidth=await page.locator('#v2ReportDlg .v2-top').evaluate(el=>({scroll:el.scrollWidth,client:el.clientWidth}));
    assert(reportTopWidth.scroll<=reportTopWidth.client,`report return header overflows: ${JSON.stringify(reportTopWidth)}`);
    await page.setViewportSize({width:360,height:800});
    await page.locator('#v2BackToDiscovery').click();
    assert.equal(await page.locator('#v2ReportDlg').evaluate(el=>el.open),false);
    assert.equal(await page.locator('#v2DiscoverDlg').evaluate(el=>el.open),true);
    assert.equal(await page.locator('#v2DiscoverResults [data-v2-card]').count(),1);
    assert.equal(await page.locator('#v2DiscoverResults [data-v2-listing="일반매물:synthetic-1"]')
      .evaluate(el=>el===document.activeElement),true);
    assert.equal(await page.locator('#v2DiscoverResults [data-watch-key="일반매물:synthetic-1"]').getAttribute('aria-pressed'),'false');
    await page.locator('#v2DiscoverResults [data-v2-next]').click();
    await page.getByText('두번째 후보').waitFor();
    await page.locator('#v2DiscoverResults [data-v2-listing="일반매물:synthetic-2"]').click();
    await page.locator('#v2BackToDiscovery').click();
    assert.equal(await page.locator('#v2DiscoverResults [data-v2-card]').count(),2);
    await maxPriceInput.fill('61000');
    await page.locator('#v2DiscoverForm').getByRole('button',{name:'후보 찾기'}).click();
    const staleCard=page.locator('#v2DiscoverResults [data-v2-group="verify"] [data-v2-card]');
    await staleCard.waitFor();
    assert.match(await staleCard.textContent(),/지난 수집 호가 12억원 · 현재 호가 미확인/);
    assert.match(await staleCard.textContent(),/판정 보류 이유: 지난 수집 호가는 설정한 상한보다 높았습니다/);
    assert.match(await page.locator('#v2DiscoverResults').textContent(),/지난 호가가 예산을 넘는 후보는 뒤로/);
    await maxPriceInput.fill('62000');
    await page.locator('#v2DiscoverForm').getByRole('button',{name:'후보 찾기'}).click();
    const conflictCard=page.locator('#v2DiscoverResults [data-v2-group="verify"] [data-v2-card]');
    await conflictCard.waitFor();
    assert.match(await conflictCard.textContent(),/원천 정보 충돌 · 표시 호가 12억원 · 현재 호가 미확인/);
    assert.match(await conflictCard.textContent(),/판정 보류 이유: 같은 원천 ID/);
    assert.doesNotMatch(await conflictCard.textContent(),/양보할 점: 현재 알려진 조건/);
    assert.match(await conflictCard.textContent(),/판매 여부와 실제 호가/);
    await maxPriceInput.fill('');
    await page.locator('#v2DiscoverForm').getByRole('button',{name:'후보 찾기'}).click();
    await page.getByText('첫번째 후보').waitFor();
    await page.locator('#v2DiscoverExtra > summary').click();
    await page.locator('#v2DiscoverForm [name=min_rooms]').fill('16');
    await page.locator('#v2DiscoverExtra > summary').click();
    const beforeInvalid=discoveryPayloads.length;
    await page.locator('#v2DiscoverForm').getByRole('button',{name:'후보 찾기'}).click();
    assert.equal(discoveryPayloads.length,beforeInvalid,'hidden invalid criteria must not submit');
    assert.equal(await page.locator('#v2DiscoverExtra').evaluate(el=>el.open),true,'reveal the invalid extra criterion');
    await page.locator('#v2DiscoverForm [name=min_rooms]').fill('3');
    assert.match(await page.locator('#v2DiscoverExtraSummary').textContent(),/추가 조건 1개 적용/);
    await page.locator('#v2DiscoverForm').getByRole('button',{name:'후보 찾기'}).click();
    assert.equal(discoveryPayloads.at(-1).min_rooms,3);
    assert.match(await page.locator('#v2DiscoverResults [data-v2-card]').first().textContent(),/방 3개/);
    await page.locator('#v2DiscoverForm [name=min_rooms]').fill('');
    await page.locator('#v2DiscoverForm [name=move_in_by]').fill('2026-12-31');
    await page.locator('#v2DiscoverForm').getByRole('button',{name:'후보 찾기'}).click();
    assert.equal(discoveryPayloads.at(-1).move_in_by,'2026-12-31');
    await page.locator('#v2DiscoverResults [data-v2-group="verify"] [data-v2-occupancy]').click();
    await page.getByText(/원천 표시: 2026-12-08 입주 가능/).waitFor();
    assert.equal(await page.locator('#v2DiscoverResults [data-v2-group="matched"] [data-v2-card]').count(),1);
    occupancyChecked=false;
    await page.locator('#v2DiscoverForm [name=move_in_by]').fill('2026-11-30');
    await page.locator('#v2DiscoverForm').getByRole('button',{name:'후보 찾기'}).click();
    await page.locator('#v2DiscoverResults [data-v2-occupancy]').click();
    await page.getByRole('status').getByText(/요청한 2026-11-30보다 늦어 기본 후보에서 제외/).waitFor();
    assert.equal(await page.locator('#v2DiscoverResults [data-v2-card]').count(),0);
    await page.locator('#v2DiscoverForm [name=move_in_by]').fill('');
    await page.locator('#v2DiscoverForm [name=max_commute_minutes]').fill('60');
    await page.locator('#v2DiscoverForm').getByRole('button',{name:'후보 찾기'}).click();
    assert.equal(discoveryPayloads.at(-1).max_commute_minutes,60);
    await page.locator('#v2DiscoverResults [data-v2-commute]').click();
    await page.getByText(/대중교통 안내 54분/).first().waitFor();
    assert.equal(await page.locator('#v2DiscoverResults [data-v2-group="matched"] [data-v2-card]').count(),1);
    commuteChecked=false;
    await page.locator('#v2DiscoverForm [name=max_commute_minutes]').fill('45');
    await page.locator('#v2DiscoverForm').getByRole('button',{name:'후보 찾기'}).click();
    await page.locator('#v2DiscoverResults [data-v2-commute]').click();
    await page.getByRole('status').getByText(/설정한 45분을 넘어 기본 후보에서 제외/).waitFor();
    assert.equal(await page.locator('#v2DiscoverResults [data-v2-card]').count(),0);
    await page.locator('#v2DiscoverForm [name=max_commute_minutes]').fill('');
    await page.locator('#v2DiscoverForm [name=max_monthly_manwon]').fill('200');
    await page.locator('#v2DiscoverForm').getByRole('button',{name:'후보 찾기'}).click();
    await page.getByText(/총 월 상환 약 120만원/).waitFor();
    assert.match(await page.locator('#v2DiscoverResults').textContent(),/후보는 확인 필요로 분류/);
    assert.match(await page.locator('#v2DiscoverResults h3').textContent(),/확인 필요/);
    await page.locator('#v2DiscoverForm [name=max_monthly_manwon]').fill('');
    await page.locator('#v2DiscoverForm .v2-preferences summary').first().click();
    await page.locator('#v2DiscoverForm [name=prefer_max_price_manwon]').fill('50000');
    await page.locator('#v2DiscoverForm [name=prefer_min_area_m2]').fill('84');
    await page.locator('#v2DiscoverForm').getByRole('button',{name:'후보 찾기'}).click();
    const preferenceDetail=page.locator('#v2DiscoverResults .v2-discovery-more').first();
    await preferenceDetail.getByText(/선호 기준 2\/3개 · 자료 2\/3개 확인/).waitFor();
    assert.equal(await preferenceDetail.getAttribute('open'),null);
    await preferenceDetail.locator('summary').click();
    assert.match(await preferenceDetail.textContent(),/부합: 선호 지역·선호 호가/);
    await page.locator('#v2DiscoverForm [name=priority]').selectOption('price');
    await page.locator('#v2DiscoverForm').getByRole('button',{name:'후보 찾기'}).click();
    const priorityDetail=page.locator('#v2DiscoverResults .v2-discovery-more').first();
    await priorityDetail.locator('summary').click();
    await page.getByText(/호가 우선\(2배\) · 적합도 75\/100 · 확인도 75\/100/).waitFor();
    assert.equal(discoveryPayloads.at(-1).priority,'price');
    assert.equal(await page.getByText('조건초과 후보').count(),0);
    await page.locator('#v2DiscoverForm [name=include_exceeded]').check();
    await page.locator('#v2DiscoverForm').getByRole('button',{name:'후보 찾기'}).click();
    await page.getByText('조건초과 후보').waitFor();
    assert.match(await page.locator('#v2DiscoverResults [data-v2-group="exceeded"]').textContent(),/구매 가능 추천이 아닙니다/);
    assert.equal(discoveryPayloads.at(-1).include_exceeded,true);
    await page.locator('#v2DiscoverForm [name=include_exceeded]').uncheck();
    await page.locator('#v2DiscoverForm [name=region_mode]').selectOption('must');
    await page.locator('#v2DiscoverForm [name=region_code]').selectOption('11150');
    await page.locator('#v2DiscoverForm').getByRole('button',{name:'후보 찾기'}).click();
    await page.getByText(/조건 초과 1건을 비교용으로 보려면/).waitFor();
    assert.equal(await page.locator('#v2DiscoverResults [data-v2-card]').count(),0);
    await page.locator('#v2DiscoverResults [data-v2-relax=region_code]').click();
    assert.equal(await page.locator('#v2DiscoverForm [name=region_code]').evaluate(el=>el===document.activeElement),true);
    assert.equal(await page.locator('#v2DiscoverForm [name=region_code]').inputValue(),'11150');
    await page.locator('#v2DiscoverForm [name=region_mode]').selectOption('prefer');
    await page.locator('#v2DiscoverForm [name=region_code]').selectOption('11160');
    await page.locator('#v2DiscoverForm [name=max_monthly_manwon]').fill('200');
    await page.locator('#v2DiscoverForm').getByRole('button',{name:'후보 찾기'}).click();
    await page.locator('[data-v2-finance-setup]').click();
    assert.equal(await page.locator('#v2DiscoverDlg').evaluate(el=>el.open),false);
    assert.equal(await page.locator('#view-mypage').isVisible(),true);
    await page.evaluate(()=>SignalV2.openDiscovery());
    await page.locator('#v2DiscoverForm [name=max_monthly_manwon]').fill('');
    await page.locator('#v2DiscoverForm [name=max_commute_minutes]').fill('60');
    await page.locator('#v2DiscoverForm [name=region_code]').selectOption('11160');
    await page.locator('#v2DiscoverForm').getByRole('button',{name:'후보 찾기'}).click();
    await page.getByText(/내 정보에서 직장 위치를 먼저 저장하세요/).waitFor();
    assert.equal(await page.locator('#v2DiscoverResults [data-v2-commute]').count(),0);
    await page.locator('[data-v2-work-setup]').click();
    assert.equal(await page.locator('#mp_work').evaluate(el=>el===document.activeElement),true);
    await page.evaluate(()=>SignalV2.openDiscovery('중구'));
    await page.getByText(/선택한 지역을 확인할 수 없습니다/).waitFor();
    assert.equal(await page.locator('#v2DiscoverForm [type=submit]').isDisabled(),true);
    await page.locator('#v2DiscoverForm [name=region_code]').selectOption('28125');
    await page.locator('#v2DiscoverForm').getByRole('button',{name:'후보 찾기'}).click();
    assert.equal(discoveryPayloads.at(-1).prefer_region_code,'28125');
    await page.evaluate(()=>document.getElementById('v2DiscoverDlg').close());
    await page.evaluate(()=>{
      window.__savedPagingFetch=window.fetch;
      window.fetch=(input,...args)=>{
        const url=new URL(String(input),location.href);
        if(url.pathname==='/api/v2/report-snapshots'&&(!args[0]||!args[0].method)){
          const older=!!url.searchParams.get('cursor');
          const n=older?1:2;
          return Promise.resolve({ok:true,json:async()=>({items:[{
            report_id:String(n).repeat(64),subject_key:`kb:${n}`,kind:'지역',
            name:`저장 지역 ${n}`,asof:'2026-09-21',saved_at:1780000000-n}],
            next_cursor:older?null:'older-page'})});
        }
        return window.__savedPagingFetch(input,...args);
      };
    });
    await page.evaluate(()=>SignalV2.openSavedReports());
    await page.getByText('저장 지역 2').waitFor();
    assert.match(await page.locator('#v2ReportBody').textContent(),/삭제 전까지 보관하며 공개 공유 링크는 만들지 않습니다/);
    await page.locator('#v2ReportBody').getByRole('button',{name:'이전 저장본 더 보기'}).click();
    await page.getByText('저장 지역 1').waitFor();
    assert.equal(await page.locator('#v2ReportBody [data-saved-report]').count(),2);
    await page.evaluate(()=>{window.fetch=window.__savedPagingFetch;delete window.__savedPagingFetch;});
    await page.evaluate(()=>{
      window.__notePagingFetch=window.fetch;
      window.__noteRecord=(id,key,thesis)=>({id,subject_type:'region',subject_key:key,
        thesis,counter_condition:'가격이 달라지면 재검토',horizon_weeks:12,revision:1,report_id:null});
      window.fetch=(input,...args)=>{
        const url=new URL(String(input),location.href);
        if(url.pathname==='/api/v2/decision-notes'&&(!args[0]||!args[0].method)){
          if(url.searchParams.get('subject_key')==='A')
            return new Promise(resolve=>{window.__resolveNoteA=()=>resolve({ok:true,json:async()=>({
              notes:[window.__noteRecord(1,'A','늦은 기록')],next_cursor:null})});});
          const older=url.searchParams.get('cursor')==='older-note';
          const key=url.searchParams.get('subject_key');
          const notes=key==='B'?[window.__noteRecord(2,'B','새 대상 기록')]:
            [window.__noteRecord(older?3:4,'전체',older?'과거 기록':'최신 기록')];
          return Promise.resolve({ok:true,json:async()=>({notes,
            next_cursor:key||older?null:'older-note'})});
        }
        return window.__notePagingFetch(input,...args);
      };
    });
    await page.evaluate(()=>SignalV2.openNote('region','A'));
    await page.evaluate(()=>SignalV2.openNote('region','B'));
    await page.getByText('새 대상 기록').waitFor();
    await page.evaluate(()=>window.__resolveNoteA());
    await page.waitForTimeout(20);
    assert.doesNotMatch(await page.locator('#v2NoteList').textContent(),/늦은 기록/);
    await page.evaluate(()=>SignalV2.openNotes());
    await page.getByText('최신 기록').waitFor();
    await page.locator('#v2NoteList [data-note-more]').click();
    await page.getByText('과거 기록').waitFor();
    assert.equal(await page.locator('#v2NoteList [data-note-edit]').count(),2);
    assert.equal(await page.locator('#v2NoteList [data-note-more]').count(),0);
    await page.evaluate(()=>{document.getElementById('v2NoteDlg').close();window.fetch=window.__notePagingFetch;
      delete window.__notePagingFetch;delete window.__noteRecord;delete window.__resolveNoteA;});
    await page.evaluate(()=>{
      window.__validationFetch=window.fetch;
      window.fetch=(input,...args)=>{
        const url=new URL(String(input),location.href);
        if(url.pathname==='/api/v2/decision-notes' && args[0]?.method==='POST')
          return Promise.resolve(new Response(JSON.stringify({detail:'관심 이유를 1~500자로 입력해 주세요.'}),
            {status:422,headers:{'Content-Type':'application/json'}}));
        if(url.pathname==='/api/v2/discovery' && args[0]?.method==='POST')
          return Promise.resolve(new Response(JSON.stringify({detail:'호가·면적·방 개수·통근시간 등 숫자 조건을 다시 확인해 주세요.'}),
            {status:422,headers:{'Content-Type':'application/json'}}));
        return window.__validationFetch(input,...args);
      };
      SignalV2.openNote('region','테스트구');
    });
    await page.locator('#v2NoteForm [name="thesis"]').fill('관심 이유');
    await page.locator('#v2NoteForm [name="counter_condition"]').fill('가격 하락');
    await page.locator('#v2NoteForm button[type="submit"]').click();
    await page.getByText('관심 이유를 1~500자로 입력해 주세요.',{exact:true}).waitFor();
    await page.evaluate(()=>{document.getElementById('v2NoteDlg').close();SignalV2.openDiscovery();});
    await page.locator('#v2DiscoverForm').getByRole('button',{name:'후보 찾기'}).click();
    await page.getByText('호가·면적·방 개수·통근시간 등 숫자 조건을 다시 확인해 주세요.',{exact:true}).waitFor();
    await page.evaluate(()=>{document.getElementById('v2DiscoverDlg').close();window.fetch=window.__validationFetch;
      delete window.__validationFetch;});
    for (const width of [390, 620, 1280]) {
      await page.setViewportSize({width,height:844});
      await page.evaluate(()=>SignalV2.openDiscovery());
      await page.locator('#v2DiscoverForm').getByRole('button',{name:'후보 찾기'}).click();
      await page.locator('#v2DiscoverResults [data-v2-card]').first().waitFor();
      const layout = await page.evaluate(() => ({viewport:innerWidth,
        page:document.documentElement.scrollWidth,
        dialog:document.getElementById('v2DiscoverDlg').getBoundingClientRect().width,
        results:document.getElementById('v2DiscoverResults').scrollWidth,
        available:document.getElementById('v2DiscoverResults').clientWidth}));
      assert(layout.page<=layout.viewport,`discovery page overflows at ${width}px: ${JSON.stringify(layout)}`);
      assert(layout.dialog<=layout.viewport,`discovery dialog overflows at ${width}px: ${JSON.stringify(layout)}`);
      assert(layout.results<=layout.available,`discovery results overflow at ${width}px: ${JSON.stringify(layout)}`);
      await page.evaluate(()=>document.getElementById('v2DiscoverDlg').close());
    }
    // 360 CSS px 화면을 200% 확대했을 때의 리플로우 폭을 근사한다.
    // OS/브라우저 실제 확대·스크린리더 실사용 검증을 대신하지는 않는다.
    await page.setViewportSize({width:180,height:400});
    await page.evaluate(()=>{document.getElementById('view-all').style.display='block';});
    const zoomListingMap=await page.evaluate(()=>({viewport:innerWidth,
      page:document.documentElement.scrollWidth,
      map:document.getElementById('laMap').getBoundingClientRect().width,
      available:document.getElementById('laMap').parentElement.getBoundingClientRect().width}));
    assert(zoomListingMap.page<=zoomListingMap.viewport,`200% reflow listing page overflows: ${JSON.stringify(zoomListingMap)}`);
    assert(zoomListingMap.map<=zoomListingMap.available,`200% reflow listing map overflows: ${JSON.stringify(zoomListingMap)}`);
    await page.evaluate(()=>{document.getElementById('view-all').style.display='none';});
    await page.evaluate(()=>SignalV2.openDiscovery());
    await page.locator('#v2DiscoverForm').getByRole('button',{name:'후보 찾기'}).click();
    await page.locator('#v2DiscoverResults [data-v2-card]').first().waitFor();
    const zoomLayout=await page.evaluate(()=>({viewport:innerWidth,
      page:document.documentElement.scrollWidth,
      dialog:document.getElementById('v2DiscoverDlg').getBoundingClientRect().width,
      form:document.getElementById('v2DiscoverForm').scrollWidth,
      formAvailable:document.getElementById('v2DiscoverForm').clientWidth,
      results:document.getElementById('v2DiscoverResults').scrollWidth,
      available:document.getElementById('v2DiscoverResults').clientWidth,
      overflowing:[...document.querySelectorAll('#v2DiscoverResults *')]
        .filter(el=>el.getBoundingClientRect().right>document.getElementById('v2DiscoverResults').getBoundingClientRect().right+1)
        .slice(0,5).map(el=>({tag:el.tagName,className:el.className,text:el.textContent.slice(0,35)}))}));
    assert(zoomLayout.page<=zoomLayout.viewport,`200% reflow page overflows: ${JSON.stringify(zoomLayout)}`);
    assert(zoomLayout.dialog<=zoomLayout.viewport,`200% reflow dialog overflows: ${JSON.stringify(zoomLayout)}`);
    assert(zoomLayout.form<=zoomLayout.formAvailable,`200% reflow form overflows: ${JSON.stringify(zoomLayout)}`);
    assert(zoomLayout.results<=zoomLayout.available,`200% reflow results overflow: ${JSON.stringify(zoomLayout)}`);
    await page.evaluate(()=>document.getElementById('v2DiscoverDlg').close());
    await page.evaluate(()=>SignalV2.openListing('일반매물:synthetic-hb-1'));
    await page.locator('#v2ReportBody .v2-report-evidence > summary').waitFor();
    const zoomReport=await page.evaluate(()=>({viewport:innerWidth,
      dialog:document.getElementById('v2ReportDlg').getBoundingClientRect().width,
      body:document.getElementById('v2ReportBody').scrollWidth,
      available:document.getElementById('v2ReportBody').clientWidth,
      overflowing:[...document.querySelectorAll('#v2ReportBody *')]
        .filter(el=>el.getBoundingClientRect().right>document.getElementById('v2ReportBody').getBoundingClientRect().right-18)
        .slice(0,5).map(el=>({tag:el.tagName,className:el.className,text:el.textContent.slice(0,35)}))}));
    assert(zoomReport.dialog<=zoomReport.viewport,`200% reflow report dialog overflows: ${JSON.stringify(zoomReport)}`);
    assert(zoomReport.body<=zoomReport.available,`200% reflow report body overflows: ${JSON.stringify(zoomReport)}`);
    await page.evaluate(()=>document.getElementById('v2ReportDlg').close());
    await page.setViewportSize({width:360,height:800});
    const rollout = await page.evaluate(async()=>{
      const original=window.openListingReport;
      window._featureFlags={report_v2_enabled:true,discovery_v2_enabled:true,
        contextual_explanations_enabled:false};
      await SignalV2.paintRegion('테스트구','kb:1114000000');
      const aiHidden=!document.getElementById('v2RegionExplain');
      window._featureFlags.report_v2_enabled=false;
      window._featureFlags.discovery_v2_enabled=false;
      window.__fallbackKey=null;
      window.openListingReport=key=>{window.__fallbackKey=key;};
      SignalV2.openListing('일반매물:synthetic-hb-1');
      SignalV2.openDiscovery('테스트구');
      await SignalV2.paintRegion('테스트구','kb:1114000000');
      switchTab('signal');
      const result={aiHidden,fallbackKey:window.__fallbackKey,
        discoverClosed:!document.getElementById('v2DiscoverDlg').open,
        reportPaused:document.getElementById('haesolPanel').textContent.includes('일시 중지'),
        nickAbsent:document.getElementById('advFab')===null};
      window.openListingReport=original;
      window._featureFlags={};
      delete window.__fallbackKey;
      return result;
    });
    assert.deepEqual(rollout,{aiHidden:true,fallbackKey:'일반매물:synthetic-hb-1',
      discoverClosed:true,reportPaused:true,nickAbsent:true});
    const homeSelection=await page.evaluate(async()=>{
      document.getElementById('mp_region').value='중구';
      await _mpRegionDo();
      const choices=document.querySelectorAll('#mpRegionRes [data-region-index]').length;
      document.querySelector('#mpRegionRes [data-region-index]').click();
      const selected={choices,name:document.getElementById('mp_region').value,code:_mpRegionCode,
        status:document.getElementById('mpRegionStatus').textContent};
      document.getElementById('mp_region').value='다른 지역';
      mpRegionSearch();
      selected.cleared=_mpRegionCode===null;
      clearTimeout(_mpRegionT);
      return selected;
    });
    assert.deepEqual(homeSelection,{choices:1,name:'중구',code:'kb:1114000000',
      status:'서울 · 중구 확인됨',cleared:true});
    const homeMap=await page.evaluate(async()=>{
      const originalFetch=window.fetch;
      window.fetch=(url,...args)=>String(url).startsWith('/api/region-centroids')
        ? Promise.resolve(new Response(JSON.stringify({
            centroids:{'kb:1114000000':[37.56,126.99],중구:[37.56,126.99]},
            identities:{'kb:1114000000':{name:'중구',sido:'서울',region_id:'kb:1114000000'}}
          }),{headers:{'Content-Type':'application/json'}})) : originalFetch(url,...args);
      window.L={divIcon:o=>o,layerGroup:()=>({addTo(){return this;},remove(){}}),
        marker:()=>({bindTooltip(){return this;},addTo(){return this;},on(){},setIcon(){}}),
        featureGroup:()=>({getBounds:()=>({pad(){return this;}})})};
      myMap={invalidateSize(){},fitBounds(){}};
      _favs=new Set(); _mySearchList=[];
      _profile={거주지:'중구',거주지코드:'kb:1114000000'};
      await drawMyMap();
      const verified=_myPts.filter(p=>p.kind==='home').length;
      _profile={거주지:'부산 중구',거주지코드:'kb:1114000000'};
      await drawMyMap();
      const mismatch=_myPts.filter(p=>p.kind==='home').length;
      _profile={거주지:'중구'};
      await drawMyMap();
      const legacy=_myPts.filter(p=>p.kind==='home').length;
      const hint=document.getElementById('myMapEmpty').textContent;
      _profile={}; _favs=new Set(['region:중구']);
      _favRegionKeyByName=new Map([['중구','kb:1114000000']]);
      await drawMyMap();
      const favorite=_myPts.filter(p=>p.kind==='region').length;
      window.fetch=originalFetch;
      return {verified,mismatch,legacy,favorite,hint};
    });
    assert.equal(homeMap.verified,1);
    assert.equal(homeMap.mismatch,0);
    assert.equal(homeMap.legacy,0);
    assert.equal(homeMap.favorite,1);
    assert.match(homeMap.hint,/주소 검색 결과를 다시 선택/);
    await page.evaluate(()=>{document.getElementById('view-mymap').style.display='block';});
    for(const width of [360,180]){
      await page.setViewportSize({width,height:800});
      const layout=await page.evaluate(()=>{
        const view=document.getElementById('view-mymap');
        const map=document.getElementById('myMap'), aside=map.nextElementSibling;
        const search=document.getElementById('mmSearch');
        return {viewport:innerWidth,page:document.documentElement.scrollWidth,
          available:view.getBoundingClientRect().right,
          map:map.getBoundingClientRect().right,aside:aside.getBoundingClientRect().right,
          search:search.getBoundingClientRect().right};
      });
      assert(layout.page<=layout.viewport,`my map page overflows at ${width}px: ${JSON.stringify(layout)}`);
      assert(layout.map<=layout.available && layout.aside<=layout.available && layout.search<=layout.available,
        `my map panel overflows at ${width}px: ${JSON.stringify(layout)}`);
    }
    await page.evaluate(()=>{document.getElementById('view-mymap').style.display='none';});
    const locationCopy=await page.evaluate(()=>document.querySelector('#view-mymap aside').textContent);
    assert.match(locationCopy,/거주지 시군구 중심/);
    assert.equal(await page.locator('#imjangDlg').count(),0);
    const stationOverlay=await page.evaluate(()=>{
      const oldL=window.L, oldMap=_ms.laMap;
      const drawn=[];
      window.L={
        polyline:(points,style)=>({points,style,getBounds:()=>({pad(){return this;}})}),
        circleMarker:point=>({point,bindTooltip(label){this.label=label;return this;}}),
        layerGroup:items=>({items,addTo(){drawn.push(this);return this;},remove(){this.removed=true;}}),
      };
      const canvas=document.getElementById('laMap');
      _ms.laMap={map:{addLayer(){},getContainer(){return canvas;},fitBounds(){this.focused=true;}}};
      const data={listing:{kind:'찐매물',coordinate:[37.65,127.07]},mobility:{
        station_point:{name:'테스트역',coordinate:[37.66,127.08],straight_distance_m:550},
        station_walk:{status:'observed',minutes:8,distance_m:620,
          path:[[37.65,127.07],[37.655,127.075],[37.66,127.08]]}}};
      const routed=showV2StationRoute(data,true);
      const route={focusedCanvas:canvas.classList.contains('report-route'),points:drawn.at(-1).items[0].points.length,
        label:drawn.at(-1).items[1].label,focused:_ms.laMap.map.focused};
      data.mobility.station_walk={status:'unavailable'};
      const straight=showV2StationRoute(data);
      const fallback={restored:!canvas.classList.contains('report-route'),dash:drawn.at(-1).items[0].style.dashArray,
        label:drawn.at(-1).items[1].label,previousRemoved:drawn[0].removed};
      data.mobility.station_point.name='<img src=x onerror=alert(1)>';
      showV2StationRoute(data);
      const escaped=drawn.at(-1).items[1].label;
      clearV2StationRoute();
      window.L=oldL; _ms.laMap=oldMap;
      return {routed,route,straight,fallback,escaped};
    });
    assert.deepEqual(stationOverlay,{routed:true,route:{focusedCanvas:true,points:3,label:'테스트역 · 도보 약 8분 · 경로 620m',focused:true},
      straight:true,fallback:{restored:true,dash:'7 7',label:'테스트역 · 직선 연결 · 도보시간 미확인',previousRemoved:true},
      escaped:'&lt;img src=x onerror=alert(1)&gt; · 직선 연결 · 도보시간 미확인'});
    await page.evaluate(()=>openCalc('auction-1','검증단지'));
    assert.ok(await page.locator('#aucCash').evaluate(el=>el.getBoundingClientRect().height>=48));
    assert.ok(await page.locator('#calcDlg').evaluate(el=>{
      el.scrollTop=el.scrollHeight;
      const close=el.querySelector('.auc-header button').getBoundingClientRect();
      const bounds=el.getBoundingClientRect();
      el.scrollTop=0;
      return close.height>=48 && close.top>=bounds.top && close.bottom<=bounds.bottom;
    }));
    assert.match(await page.locator('#aucScenarioResult').textContent(),/내 자금과 사건별 비용/);
    assert.equal(await page.locator('#calcRights button').count(),0);
    assert.match(await page.locator('#calcRights').textContent(),/저장된 입력 원문은 공개하지 않습니다/);
    await page.evaluate(()=>runAuctionScenario());
    assert.match(await page.locator('#aucScenarioResult').textContent(),/아직 입찰가를 계산할 수 없어요/);
    await page.locator('#aucCash').fill('10000');
    await page.locator('#aucDeposit').fill('640');
    await page.locator('#aucTax').fill('1.1');
    await page.locator('#aucEviction').fill('200');
    await page.locator('#aucSaving').fill('1000');
    await page.evaluate(()=>runAuctionScenario());
    assert.match(await page.locator('#aucScenarioResult').textContent(),/가정상 상한/);
    assert.match(await page.locator('#aucScenarioResult').textContent(),/최대 필요 현금/);
    assert(Math.abs(auctionScenarioPayloads.at(-1).tax_rate-0.011)<1e-9);
    assert.equal(auctionScenarioPayloads.at(-1).confirmed_loan,0);
    assert.equal(auctionScenarioPayloads.at(-1).terms_version,'case-v1');
    await page.locator('#aucChecks summary').click();
    assert.equal(await page.locator('#aucChecksCount').textContent(),'0 / 7');
    await page.locator('#aucChecks [data-court=round]').check();
    await page.locator('#aucTaxChecked').check();
    assert.equal(await page.locator('#aucChecksCount').textContent(),'2 / 7');
    await page.locator('#aucTax').fill('1.2');
    assert.equal(await page.locator('#aucTaxChecked').isChecked(),false);
    assert.equal(await page.locator('#aucChecksCount').textContent(),'1 / 7');
    assert.match(await page.locator('#aucScenarioResult').textContent(),/입력이 바뀌었습니다/);
    await page.locator('#aucPurpose').selectOption('rent');
    assert.equal(await page.locator('#aucRentFields').isVisible(),true);
    assert.equal(await page.locator('#aucOwnerFields').isVisible(),false);
    await page.locator('#aucBidSlider').press('ArrowRight');
    await page.locator('#aucScenarioResult').getByText(/가정상 상한/).first().waitFor();
    assert.equal(auctionScenarioPayloads.at(-1).court_checks.round,true);
    assert.equal(auctionScenarioPayloads.at(-1).court_checks.notice,false);
    await page.route('**/api/auction/scenario/auction-1',route=>route.fulfill({status:409,json:{detail:'changed'}}));
    await page.evaluate(()=>runAuctionScenario());
    assert.match(await page.locator('#aucScenarioResult').textContent(),/기일과 최저매각가/);
    assert.doesNotMatch(await page.locator('#aucScenarioResult').textContent(),/최대 필요 현금/);
    assert.equal(await page.locator('#aucBid').isDisabled(),true);
    await page.getByRole('button',{name:'최신 조건으로 다시 열기'}).click();
    await page.locator('#aucScenarioResult').getByText(/내 자금과 사건별 비용/).waitFor();
    assert.equal(await page.locator('#aucCash').inputValue(),'');
    assert.equal(await page.locator('#aucChecksCount').textContent(),'0 / 7');
    await page.unroute('**/api/auction/scenario/auction-1');
    await page.evaluate(()=>{
      document.getElementById('calcDlg').close();
      _mtBuyOnly=false; _mtGradeSet=new Set(['A','B','C','D','E']); _focusRegion=null;
      _laData=[{유형:'경매',key:'경매:hank:1479397',source:'hank',단지명:'목록단지',지역:'수지구',
        시그널:'HELD',총액:6400,기회도:0,사건번호:'2026타경12',유찰횟수:0,입찰기일:'2026-11-11',감정가:7900,lat:37.3,lng:127.1,
        ref:{id:'hank:1479397',건물면적:79.5}}];
      renderAllListings();
      selectMsRow('laMap',0);
    });
    const hankButton=page.locator('#laList .ms-detail button[data-auction-id="hank:1479397"]');
    assert.equal(await hankButton.count(),1,'통합 매물의 경매 상세에 계산 진입점이 있어야 한다');
    assert.match(await page.locator('#laList .ms-row').textContent(),/2026-11-11 · 유찰 0회/);
    assert.match(await page.locator('#laList .ms-detail').textContent(),/사건번호.*2026타경12.*감정가.*7,900만원/s);
    await hankButton.evaluate(el=>el.click());
    await page.locator('#aucContext').getByText('목록 최저매각가').waitFor();
    assert.match(await page.locator('#aucContext').textContent(),/2026타경12/);
    assert.equal(await page.locator('#aucBidText').textContent(),'6,400만원');
    assert.match(await page.locator('#aucTermsNote').textContent(),/지난 기일/);
    assert.equal(await page.locator('#aucMissingFacts').isVisible(),true);
    assert.equal(await page.locator('#aucArea').inputValue(),'');
    assert.equal(await page.locator('#aucAssumedRights').inputValue(),'');
    await page.evaluate(()=>runAuctionScenario());
    assert.match(await page.locator('#aucScenarioResult').textContent(),/아직 입찰가를 계산할 수 없어요/);
    await page.locator('#aucArea').fill('59');
    await page.locator('#aucAssumedRights').fill('0');
    await page.locator('#aucRightsReviewed').check();
    await page.locator('#aucMarket').fill('12000');
    await page.locator('#aucCash').fill('12000');
    await page.locator('#aucDeposit').fill('640');
    await page.locator('#aucTax').fill('1.1');
    await page.locator('#aucEviction').fill('200');
    await page.locator('#aucSaving').fill('1000');
    await page.locator('#aucBuyBroker').fill('0.5');
    await page.evaluate(()=>runAuctionScenario());
    assert.match(await page.locator('#aucScenarioResult').textContent(),/가정상 상한/);
    assert.doesNotMatch(await page.locator('#aucScenarioResult').textContent(),/사용자 확인 기준 · 검토용 상한/);
    assert.equal(auctionScenarioPayloads.at(-1).exclusive_m2,59);
    assert.equal(auctionScenarioPayloads.at(-1).assumed_inherited_cost,0);
    assert.equal(auctionScenarioPayloads.at(-1).rights_reviewed,true);
    await page.evaluate(()=>renderAuction([{id:'hank:1479397',source:'hank',단지명:'목록단지',
      region:'수지구',lat:37.3,lng:127.1,최저매각가:6400}]));
    await page.evaluate(()=>selectMsRow('auctionMap',0));
    assert.equal(await page.locator('#auctionList .ms-detail button[data-auction-id="hank:1479397"]').count(),1,
      '경매 전용 화면에서도 자동 수집 후보의 계산 진입점이 있어야 한다');
    assert.deepEqual(await page.evaluate(()=>{
      const early=auctionTodayKst(new Date('2026-10-16T23:30:00Z'));
      return [daysTo('2026-10-17',early),daysTo('2026-10-18',early),
        daysTo('2026-10-16',early),daysTo('2026-02-30',early)];
    }),[0,1,-1,null],'입찰 D-day는 한국 달력 날짜로 계산해야 한다');
    const auctionOrder=await page.evaluate(()=>{
      const today=auctionTodayKst(), iso=offset=>new Date(today+offset*86400000).toISOString().slice(0,10);
      renderAuction([
        {id:'undated',단지명:'기일 미확인',region:'수지구',lat:37.3,lng:127.1,입찰기일:''},
        {id:'past',단지명:'기일 지남',region:'수지구',lat:37.3,lng:127.1,입찰기일:iso(-1)},
        {id:'soon',단지명:'내일 입찰',region:'수지구',lat:37.3,lng:127.1,입찰기일:iso(1)}]);
      return _ms.auctionMap.items.map(row=>row.id);
    });
    assert.deepEqual(auctionOrder,['soon','undated','past']);
    assert.match(await page.locator('#view-auction').textContent(),/추천 순위는 아니며/);
    await page.setViewportSize({width:180,height:800});
    const auctionLayout=await page.evaluate(()=>({viewport:innerWidth,
      dialog:document.getElementById('calcDlg').getBoundingClientRect().right,
      content:document.getElementById('aucScenarioResult').getBoundingClientRect().right}));
    assert(auctionLayout.dialog<=auctionLayout.viewport && auctionLayout.content<=auctionLayout.viewport,
      `auction simulator overflows at 180px: ${JSON.stringify(auctionLayout)}`);
    await page.evaluate(()=>document.getElementById('calcDlg').close());
    await page.setViewportSize({width:360,height:800});
    const detailCheck=await page.evaluate(()=>{
      const row={유형:'재건축',지역:'과천시',단지명:'점검',지표값:80,ref:{연식년:39,용적률:123,세대수:1000}};
      const opt=_ms.laMap.opt;
      return {sub:opt.summary(row).sub,detail:opt.detail(row),pin:opt.pinAction(row),noLookup:opt.geoq(row),missing:listingExtra({유형:'경매'}),
        dates:presaleDates({일정:[{date:'2026-12-22',label:'1순위 · 해당지역'},{date:'2026-12-22',label:'1순위 · 기타지역'}]}),
        move:[presaleMoveIn('203005'),presaleMoveIn('203013')]};
    });
    assert.match(detailCheck.sub,/용적률 123% · 1,000세대/);
    assert.match(detailCheck.detail,/과천시 정비사업 보기/);
    assert.match(detailCheck.pin,/과천시 정비사업 보기/);
    assert.equal(detailCheck.noLookup,null);
    assert.match(detailCheck.detail,/네이버 지도 검색/);
    assert.doesNotMatch(detailCheck.detail,/공고|자격|리포트/);
    assert.equal(detailCheck.missing,'기일 미확인');
    assert.match(detailCheck.dates,/2026-12-22.*해당지역<br>1순위 · 기타지역/);
    assert.deepEqual(detailCheck.move,['2030년 5월','공고 확인']);
    await page.evaluate(()=>{
      document.querySelectorAll('dialog[open]').forEach(d=>d.close());
      _mtBuyOnly=false;_mtGradeSet=new Set(['A','B','C','D','E']);_focusRegion=null;
      _watchKeys=new Set(['청약:77:11']);
      delete _mtRegionChoice.psMtFilter;
      const oldFetch=window.fetch;
      window.fetch=(u,...args)=>String(u)==='/api/presale/calendar'
        ?Promise.resolve({ok:true,json:async()=>({today:'2026-12-30',source:'ready',items:[
          {단지명:'새해아파트',시도:'서울',지역:'노원구',관리번호:'77',공고번호:'11',key:'청약:77:11',
           상태:'접수예정',입주예정:'203005',url:'https://www.applyhome.co.kr/notice',일정:[
             {date:'2026-12-31',label:'특별공급 당일'},{date:'2027-01-04',label:'1순위 · 해당지역'}]},
          {단지명:'진행단지',시도:'서울',지역:'노원구',상태:'접수중',관리번호:'78',공고번호:'21',key:'청약:78:21',
           url:'javascript:alert(1)',일정:[{date:'2026-12-31',label:'일반공급 마감'}]}]})})
        :oldFetch(u,...args);
      document.getElementById('view-all').style.display='';
      document.body.className='tab-all';
    });
    await page.locator('#laCalendar').click();
    await page.locator('#psAgenda').getByText('새해아파트').waitFor();
    assert.equal(new URL(page.url()).hash,'#presale');
    assert.equal(await page.locator('#psAgenda article').count(),1);
    assert.equal(await page.locator('#psAgenda a').getAttribute('href'),'https://www.applyhome.co.kr/notice');
    assert.equal(await page.evaluate(()=>psKoreaDay(new Date('2026-12-31T15:00:00Z'))),'2027-01-01');
    const calendarFeed=await page.evaluate(async()=>{
      const orig=window.fetch;
      const states=[];
      try{
        for(const source of ['unavailable','ready']){
          window.fetch=async()=>({ok:true,json:async()=>({source,today:'2026-12-31',items:[]})});
          await loadPresale();
          states.push([document.getElementById('psSource').textContent,
            document.getElementById('psEmpty').textContent,document.querySelector('.ps-cal-layout').hidden,
            document.querySelector('#psDays [aria-pressed=true]')?.dataset.day||null]);
        }
      }finally{window.fetch=orig;await loadPresale();}
      return states;
    });
    assert.match(calendarFeed[0][0],/불러오지 못했습니다/);
    assert.deepEqual(calendarFeed[0].slice(1),['',true,null]);
    assert.deepEqual(calendarFeed[1].slice(1),['청약홈에서 조회된 아파트 공고가 없습니다.',false,'2026-12-31']);
    assert.equal(await page.locator('#psAgenda article').count(),1);
    // Exercise real row selection, popup and pricing controls from the calendar.
    await page.evaluate(()=>{
      const original={mapSplit,plotPins,fetch:window.fetch,L:window.L,psMap:_ms.psMap};
      window.__restoreNotice=()=>{mapSplit=original.mapSplit;plotPins=original.plotPins;window.fetch=original.fetch;
        window.L=original.L;_ms.psMap=original.psMap;psFocusedKey='';psSetMode(true);};
      window.__noticeDocCalls=[];
      window.fetch=async (url,opts)=>{
        if(url==='/api/presale/location?house=77&notice=11')
          return new Response(JSON.stringify({status:'ready',point:[37.61,127.03],precision:'address',address:'서울 노원구 테스트동 21'}));
        if(url==='/api/presale/77/types?announcement=11')
          return new Response(JSON.stringify({types:[{주택형:'059.9900A',모델번호:'01',분양가:50000}]}));
        if(String(url).startsWith('/api/presale/document?')){
          window.__noticeDocCalls.push(url);
          if(window.__noticeDocCalls.length===1)return new Response(JSON.stringify({status:'pending'}));
          return new Response(JSON.stringify({status:'auto',name:'새해아파트',model_type:'059.9900A',high:50000,
            url:'https://static.applyhome.co.kr/ai/aia/getAtchmnfl.do?id=1',checked:'2026-12-30T10:31:02+09:00',
            revision:'2026-12-25',page:4,contract:['2027-01-31','2027-02-02'],options:[
            {price:500000000,label:'7층',page:5,payments:[{label:'계약금',due:'계약일',won:50000000},
              {label:'중도금 1회',due:'계약 후 1개월',won:300000000},{label:'잔금',due:'입주 지정일',won:150000000}]}]}));
        }
        return original.fetch(url,opts);
      };
      window.L={divIcon:o=>o,marker:point=>({getLatLng:()=>point,getElement:()=>null,bindPopup(html){this.html=html;return this;},
        on(){return this;},addTo(){return this;},openPopup(){window.__noticePopup=this.html;},closePopup(){}})};
      plotPins=window.__originalPlotPins;
      mapSplit=(listId,mapId,items,opt)=>{
        _ms[mapId]={listId,items,opt,coords:{},markers:{},sel:null,noticePoints:{},
          map:{setView(point,zoom){window.__noticeFocus=[point,zoom];},hasLayer:()=>true,invalidateSize(){},removeLayer(){}}};
        renderMsList(mapId,items.map((_,i)=>i));
      };
    });
    await page.getByRole('button',{name:'지도·분양가 보기'}).first().click();
    await page.locator('#psList .ps-location').getByText(/테스트동 21/).waitFor({timeout:4000});
    assert.match(await page.locator('#psList .ms-detail:visible').textContent(),/입주 예정 2030년 5월/);
    assert.equal(await page.locator('#psList .ps-state').first().evaluate(el=>el.scrollWidth<=el.clientWidth&&el.clientHeight<34),true);
    assert.deepEqual(await page.evaluate(()=>window.__noticeFocus),[[37.61,127.03],16]);
    assert.match(await page.evaluate(()=>window.__noticePopup),/새해아파트.*공고 주소 기준/);
    await page.locator('#psList .pf-open').click();
    const autoFund=page.locator('dialog.ps-funding');
    await autoFund.getByText(/청약홈 납부표 자동 분석/).waitFor({timeout:4000});
    assert.equal(await autoFund.locator('.pf-manual').isVisible(),false);
    assert.match(await autoFund.innerText(),/2027-02-28/);
    assert.match(await autoFund.getByText('납부표 5쪽 보기').getAttribute('href'),/#page=5$/);
    await autoFund.locator('[data-field=cash]').fill('30000');
    assert.match(await autoFund.innerText(),/5,000만원 부족/);
    await autoFund.locator('[data-field=move]').fill('2028-03-01');
    assert.match(await autoFund.innerText(),/2억원 부족/);
    assert.deepEqual(await page.evaluate(()=>window.__noticeDocCalls),
      Array(2).fill('/api/presale/document?source=APT&house=77&notice=11&model=01'));
    await autoFund.locator('[data-close]').click();
    await autoFund.waitFor({state:'detached'});
    await page.evaluate(()=>window.__restoreNotice());

    await page.evaluate(()=>{
      const original=window.fetch;
      let saved=null, peerAttempts=0;
      window.fetch=async (url,opts={})=>{
        if(typeof url==='string'&&url.startsWith('/api/presale/peers?')){
          if(url!=='/api/presale/peers?house=77&notice=11&area=84')throw Error('unexpected query');
          if(++peerAttempts===1 || peerAttempts>=3)return new Response(JSON.stringify({status:'pending'}));
          return new Response(JSON.stringify({status:'ready',dong:'테스트동',area:84,since:'2026-07',through:'2026-12-30',
            items:[{name:'비교단지',count:3,median:32500,through:'2026-12-15'}]}));
        }
        if(url==='/api/presale/strategy'){
          if(opts.method==='PUT')saved=JSON.parse(opts.body);
          if(opts.method==='DELETE')saved=null;
          return new Response(JSON.stringify({plan:saved}));
        }
        if(url==='/api/presale/strategy/matches'||url==='/api/presale/strategy/preview')return new Response(JSON.stringify({
          today:'2026-12-30', over_budget: url.endsWith('/preview')?[{
            단지명:'최저가 확인 단지',구분:'예산 초과',주택형:'084B',경로:'일반 1순위 해당지역',
            시작:'2027-01-05',종료:'2027-01-05',일정:'예정',최고가:68000,가격판정:'최저가도 예산 초과',
            가격근거:{최저가:58000,정정일:'2026-12-28',확인일:'2026-12-30',url:'https://example.com/revision',쪽:1},확인:[]}]:[],
          matches:[{단지명:'비교할 단지',구분:'검토 후보',주택형:'084A',경로:'일반 1순위 해당지역',
            원천유형:'APT',관리번호:'77',공고번호:'11',원문분석:{status:'reviewed',page:7,info_pages:'4~5, 8',
              published:'2026-12-20',checked:'2026-12-30T10:30:00+09:00',priority:'지역 우선 조건',rank_one:'통장 확인',
              opens:'09:00',closes:'17:30',contract:['2027-01-09','2027-01-11'], options:[
                {label:'1층',price:370000000,payments:[{label:'계약금',due:'계약일',won:37000000},{label:'잔금',due:'계약 후 30일 이내',won:333000000}]},
                {label:'2층',price:380000000,payments:[{label:'계약금',due:'계약일',won:38000000},{label:'잔금',due:'계약 후 30일 이내',won:342000000}]}]},
            시작:'2027-01-02',종료:'2027-01-02',일정:'예정',최고가:38000,가격판정:'상한 이내',확인:['정정공고']}] }));
        return original(url,opts);
      };
    });
    await page.locator('#psStrategyMode').click();
    await page.locator('#psPlan [name=regions]').waitFor();
    await page.locator('#psPlan .ps-regions').getByText('경기 남부').click();
    await page.locator('#psPlan .ps-regions').getByText('서울').click();
    assert.equal(await page.locator('#psPlan [name=regions]').inputValue(),'경기 남부, 서울');
    for(const [name,value] of Object.entries({regions:'대전',year:'2028',area:'84',ceiling:'45000'})){
      await page.locator('#psPlan [name='+name+']').fill(value);
    }
    await page.locator('#psPreview').click();
    await page.locator('#psPlanStatus').getByText(/미리보기 · 미저장/).waitFor();
    assert.equal(await page.locator('#psPlanClear').isVisible(),false);
    assert.match(await page.locator('#psPlanResults').textContent(),/3억 8,000만원/);
    const fundDialog=page.locator('dialog.ps-funding');
    await page.locator('#psPlanResults > article .pf-open').click();
    await fundDialog.waitFor();
    assert.match(await fundDialog.innerText(),/2027-02-08/);
    await fundDialog.locator('[data-field=contract]').fill('2027-01-11');
    await fundDialog.locator('[data-field=cash]').fill('3800');
    assert.match(await fundDialog.innerText(),/2027-02-10/);
    assert.match(await fundDialog.innerText(),/3억 4,200만원 부족/);
    await fundDialog.locator('[data-field=variant]').selectOption('0');
    assert.match(await fundDialog.innerText(),/3억 3,200만원 부족/);
    await fundDialog.locator('.pf-loans summary').click();
    await fundDialog.locator('[data-field=loan1]').fill('20000');
    assert.match(await fundDialog.innerText(),/1억 3,200만원 부족/);
    await fundDialog.locator('.pf-flows summary').click();
    await fundDialog.locator('[data-add]').click();
    await fundDialog.locator('[data-field=day]').fill('2027-02-10');
    await fundDialog.locator('[data-field=value]').fill('1200');
    assert.match(await fundDialog.innerText(),/1억 2,000만원 부족/);
    await fundDialog.locator('.pf-market button').click();
    await fundDialog.getByText('3억 2,500만원',{exact:true}).waitFor();
    await fundDialog.locator('.pf-market button').click();
    await fundDialog.getByText(/실거래 수집이 길어지고 있습니다/).waitFor();
    assert(await fundDialog.locator('.pf-market button').isEnabled());
    for(const width of [1280,360,320]){
      await page.setViewportSize({width,height:800});
      const dims=await fundDialog.evaluate(el=>[el.scrollWidth,el.clientWidth]);
      assert(dims[0]<=dims[1]+1,'funding overflow '+width+' '+dims);
    }
    await page.keyboard.press('Escape');
    await fundDialog.waitFor({state:'detached'});
    await page.locator('#psPlanResults > article .pf-open').click();
    assert.equal(await fundDialog.locator('[data-field=cash]').inputValue(),'');
    await fundDialog.locator('[data-close]').click();
    await fundDialog.waitFor({state:'detached'});
    assert.equal(await page.getByText('최저가 확인 단지',{exact:true}).isVisible(),false);
    await page.locator('#psPlanResults > details > summary').click();
    assert.equal(await page.getByText('최저가 확인 단지',{exact:true}).isVisible(),true);
    assert.match(await page.locator('#psPlanResults > details').textContent(),/5억 8,000만원/);
    assert.equal(await page.getByRole('link',{name:'정정공고 1쪽'}).getAttribute('href'),'https://example.com/revision');
    await page.locator('#psPlanResults > details .pf-open').click();
    await fundDialog.locator('[data-field=contract]').fill('2027-02-01');
    await fundDialog.locator('[data-field=deposit]').fill('6000');
    await fundDialog.locator('[data-field=balance]').fill('60000');
    await fundDialog.locator('[data-field=balanceDay]').fill('2027-05-01');
    assert.match(await fundDialog.innerText(),/합계와 분양가/);
    await fundDialog.locator('[data-round]').click();
    await fundDialog.locator('[data-field=day]').fill('2027-03-01');
    await fundDialog.locator('[data-field=value]').fill('2000');
    assert.match(await fundDialog.innerText(),/6억 8,000만원/);
    await fundDialog.locator('.pf-manual summary').click();
    await fundDialog.locator('textarea').fill('670,000,000 60,000,000 20,000,000 590,000,000');
    await fundDialog.getByRole('button',{name:'금액 읽기'}).click();
    assert.equal(await fundDialog.locator('[data-field=deposit]').inputValue(),'6000');
    assert.equal(await fundDialog.locator('[data-field=balanceDay]').inputValue(),'2027-05-01');
    await fundDialog.getByRole('button',{name:'확인한 금액 적용'}).click();
    const roundKind=fundDialog.locator('.pf-extra [data-field=kind]');
    assert.equal(await roundKind.inputValue(),'');
    assert.equal(await fundDialog.locator('[data-field=balanceDay]').inputValue(),'');
    assert.match(await fundDialog.locator('.pf-output').innerText(),/각 회차/);
    await roundKind.selectOption('interim');
    await fundDialog.locator('.pf-extra [data-field=day]').fill('2027-03-01');
    await fundDialog.locator('[data-field=balanceDay]').fill('2027-05-01');
    assert.match(await fundDialog.locator('.pf-output').innerText(),/6억 7,000만원/);
    await fundDialog.locator('[data-close]').click();
    await fundDialog.waitFor({state:'detached'});
    for(const width of [1280,360,320]){
      await page.setViewportSize({width,height:800});
      const dims=await page.locator('#psStrategy').evaluate(e=>[e.scrollWidth,e.clientWidth]);
      assert(dims[0]<=dims[1]+1,'strategy overflow '+width+' '+dims);
    }
    await page.setViewportSize({width:360,height:800});
    await page.locator('#psPlan button[type=submit]').click();
    await page.locator('#psPlanStatus').getByText(/저장한 조건/).waitFor();
    await page.locator('#psPlanResults').getByText(/비교할 단지/).waitFor();
    assert.equal(await page.locator('#psPlanResults article').count(),1);
    await page.locator('#psPlanResults summary').click();
    assert.ok(await page.locator('#psPlanResults li').getByText('정정공고').isVisible());
    await page.evaluate(()=>{
      const row={시작:'2025-01-02',일정:'오늘 · 온라인 접수 시간',원문분석:{status:'reviewed',opens:'09:00',closes:'17:30'}};
      psWatchSlots({today:row.시작,matches:[],over_budget:[row]},
        document.getElementById('psPlanResults'),document.getElementById('psPlanStatus'));
    });
    assert.equal(await page.locator('#psPlanResults article').count(),0);
    assert.match(await page.locator('#psPlanStatus').textContent(),/마감 시각이 지났습니다/);
    assert.equal(await page.evaluate(()=>psSlotBoundary({today:'2026-12-21',matches:[{
      시작:'2026-12-21',일정:'오늘 · 시작 전',원문분석:{status:'reviewed',opens:'09:00',closes:'17:30'}}]})),
      Date.parse('2026-12-21T00:00:00Z'));
    await page.evaluate(()=>psPlanAction());
    assert.equal(await page.locator('#psPlan [name=regions]').inputValue(),'대전');
    assert.equal(await page.locator('#psPlanResults article').count(),1);
    await page.locator('#psStrategyEdit > summary').click();
    page.once('dialog',dialog=>dialog.accept());
    await page.locator('#psPlanClear').click();
    await page.locator('#psPlanStatus').getByText('조건을 삭제했습니다.').waitFor();
    assert.equal(await page.locator('#psPlanResults article').count(),0);
    await page.locator('#psCalendarMode').click();
    assert.deepEqual(await page.locator('.ps-modes [aria-pressed=true]').allTextContents(),['월간 달력']);
    await page.locator('#psShowPast').check();
    assert.equal(await page.locator('#psAgenda article').count(),2);
    assert(await page.locator('#psAgenda').evaluate(el=>{
      const rows=el.querySelectorAll('article');
      return el.scrollWidth<=el.clientWidth+1 &&
        getComputedStyle(el.querySelector('h3')).backgroundColor!==getComputedStyle(el).backgroundColor &&
        parseFloat(getComputedStyle(rows[0]).borderBottomWidth)>0 &&
        parseFloat(getComputedStyle(rows[1]).paddingTop)>=12;
    }));
    assert.equal(await page.locator('#psAgenda article').filter({hasText:'진행단지'}).locator('a').getAttribute('href'),'https://www.applyhome.co.kr/');
    await page.locator('#psSavedOnly').check();
    assert.equal(await page.locator('#psAgenda article').count(),1);
    await page.evaluate(()=>{window.scrollTo(0,0);document.getElementById('view-presale').scrollTop=0;});
    await page.locator('#psDays [data-day="2026-12-31"]').press('ArrowRight');
    assert.equal(await page.locator('#psMonthLabel').textContent(),'2027년 1월');
    assert.equal(await page.locator('#psAgenda article').count(),0);
    await page.locator('#psDays [data-day="2027-01-04"]').click();
    assert.match(await page.locator('#psAgenda').textContent(),/1순위 · 해당지역/);
    for(const width of [1280,360,180]){
      await page.setViewportSize({width,height:800});
      const dims=await page.locator('#psCalendar').evaluate(e=>[e.scrollWidth,e.clientWidth]);
      assert(dims[0]<=dims[1]+1,'calendar overflow '+width+' '+dims);
    }
    await page.evaluate(async()=>{
      _focusRegion='서초구'; _mtBuyOnly=true; psJump='청약:78:21';
      await loadPresale();
    });
    assert.equal(await page.locator('#psToolbar').isVisible(),false);
    assert.equal(await page.locator('#psAgenda article').count(),1);
    assert.match(await page.locator('#psAgenda').textContent(),/진행단지/);
    await page.locator('#psClearFocus').click();
    assert.equal(await page.locator('#psAgenda article').count(),0);
    assert.deepEqual(await page.evaluate(()=>[_focusRegion,_mtBuyOnly]),['서초구',true]);
    await page.evaluate(()=>{clearTimeout(psTimer);});
    await page.evaluate(()=>SignalV2.openListing('일반매물:synthetic-hb-1'));
    await page.locator('#v2Funds').click();
    await page.locator('#hcHomes').getByText(/매물 호가/).waitFor();
    assert.equal(await page.evaluate(()=>manualHomes[0].asking),50000);
    await page.locator('#hcHomes button').click();
    serverClientVersion='synthetic-v2';
    await page.route('**/api/issued-performance',route=>route.fulfill({json:{asof:'2026-11-16',groups:[
      {grade:'매수',evaluated:2,waiting:7,weeks:2,hit_pct:null,first_due:'2027-01-11'}],excluded:{},
        early:{groups:[{grade:'매수',evaluated:6,waiting:3,weeks:2,hit_pct:null,method_count:2,cohorts:[
          {identified:true,from:'2026-10-05',through:'2026-10-05',evaluated:4,weeks:1,hit_pct:null},
          {identified:false,from:'2026-09-28',through:'2026-09-28',evaluated:2,weeks:1,hit_pct:null}]}],excluded:{}}}}));
    await page.route('**/api/backtest',route=>route.fulfill({json:{by_signal:[],주의:[]}}));
    await page.evaluate(()=>{window._signalAppReady=true; return openScoreboard();});
    await page.locator('#issuedResults').getByText(/평가 2건.*대기 7건/).waitFor();
    assert.doesNotMatch(await page.locator('#issuedResults').textContent(),/방향 일치/);
    assert.equal(await page.locator('#scoreBody').isVisible(),false);
    await page.locator('#issuedResults').getByText(/KB 기준일 2027-01-11/).waitFor();
    await page.locator('#issuedResults summary').filter({hasText:'4주 중간 관측'}).click();
    await page.locator('#issuedResults').getByText(/평가 6건.*대기 3건/).waitFor();
    await page.locator('#issuedResults summary').filter({hasText:'판정 방식별로 보기'}).click();
    await page.locator('#issuedResults').getByText('방식 1 · 4건').waitFor();
    await page.locator('#issuedResults').getByText('계산 기준 미확인 · 2건').waitFor();
    await page.locator('#reconstructedScore summary').click();
    assert.equal(await page.locator('#scoreBody').isVisible(),true);
    await page.getByRole('button',{name:'비교 닫기'}).click();
    await page.evaluate(()=>{window._signalAppReady=true; return checkClientVersion(true);});
    assert.equal(await page.locator('#clientUpdateBanner').isVisible(),true);
    assert.equal(await page.getByRole('button',{name:'새 화면으로 갱신'}).isVisible(),true);
    assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),true,
      'the deployment warning must not overflow a 180px reflow');
    await page.setViewportSize({width:390,height:844});
    const initialProfile=await page.evaluate(()=>JSON.stringify(_profile));
    const writesBefore=calls.filter(url=>url==='/api/profile').length;
    await page.evaluate(()=>openGajeom());
    await page.locator('#gj_family').fill('-1');
    assert(await page.locator('#gjTransfer').isDisabled());
    await page.locator('#gj_family').fill('3');
    await page.locator('#gj_nohouse').fill('9');
    await page.locator('#gj_account').fill('48');
    assert.match(await page.locator('#gajeomOut').textContent(),/예상 가점 46/);
    await page.locator('#gjTransfer').click();
    assert.equal(await page.locator('#mp_family').inputValue(),'3');
    assert.equal(await page.evaluate(()=>JSON.stringify(_profile)),initialProfile);
    assert.equal(calls.filter(url=>url==='/api/profile').length,writesBefore);
    await page.evaluate(()=>{
      window._signalAppReady=false;
      const previous=window.fetch;
      window.fetch=async (url,...args)=>{
        const source=decodeURIComponent(String(url));
        if(source.startsWith('/api/redev/candidates/')){
          const region=source.split('/').pop();
          if(region==='이전구')await new Promise(resolve=>window.finishOldDistrict=resolve);
          return new Response(JSON.stringify({region,candidates:[
            {단지명:region+' 주공',잠재력:82,연식년:35,용적률:160,세대수:1200,평단가:2500}]}));
        }
        if(source.startsWith('/api/redev/value-calc?'))
          return new Response(JSON.stringify({신축추정가치:150000,총투입:130000,예상차익:20000,ROI:15.4,연환산ROI:3.1}));
        if(source.startsWith('/api/redev/zones?'))
          return new Response(JSON.stringify({total:1,zones:[{구역명:'첫 정비구역',구분:'재개발',위치:'서울 점검동 123',면적:52000}]}));
        return previous(url,...args);
      };
      _laData=[{유형:'재건축',지역:'이전구'},{유형:'재건축',지역:'과천시'}];
      mapSplit=window.__realSplit;
      delete _ms.rdCandMap;
      openRedev('이전구');
    });
    await page.locator('#rdRegion').selectOption('과천시');
    await page.locator('#rdCandList .ms-row').getByText(/과천시 주공/).waitFor({timeout:3000});
    await page.evaluate(()=>window.finishOldDistrict());
    assert.equal(await page.locator('#rdRegion').inputValue(),'과천시');
    assert.match(await page.locator('#rdCandList').textContent(),/과천시 주공.*용적률 160%/s);
    assert.match(await page.locator('#rdCandList .ms-viewport-hint').innerText(),/위치를 확인하지 못해 목록/);
    assert.equal(await page.locator('#rdCandMap').isVisible(),false);
    await page.locator('#rdCandList .ms-row').click();
    const search=page.locator('#rdCandList a[href^="https://map.naver.com/p/search/"]');
    assert.equal(decodeURIComponent(await search.getAttribute('href')),'https://map.naver.com/p/search/과천시 주공');
    assert.equal(await page.evaluate(()=>_ms.rdCandMap.sel),0);
    const mapModes=await page.evaluate(async()=>{
      const before=_ms.laMap;
      const panel=document.getElementById('laResults'),toggle=document.getElementById('laMapSwitch');
      const {opt,items}=_ms.rdCandMap;
      const map={invalidateSize(){},on(){},getBounds(){return {contains:()=>true,getSouth:()=>37,getWest:()=>126,getNorth:()=>38,getEast:()=>127};}};
      const original={plotPins,L:window.L};
      try{
        window.L={latLng:(lat,lng)=>[lat,lng]};
        plotPins=()=>{};
        _ms.laMap={map,markers:{},sel:null,_vpLocked:true};
        panel.classList.add('show-map');
        toggle.setAttribute('aria-pressed','true');
        await mapSplit('laList','laMap',items,opt);
        const empty=[panel.classList.contains('list-only'),panel.classList.contains('show-map'),
          toggle.hidden,toggle.getAttribute('aria-pressed'),_ms.laMap._vpLocked];
        toggle.hidden=false;
        await mapSplit('laList','laMap',[...items,{...items[0],map_point:[37.429,126.987]}],opt);
        const coords=_ms.laMap.coords;
        const hint=document.querySelector('#laList .ms-viewport-hint').textContent;
        const shared={...items[0],동:'부림동',map_point:[37.429,126.987],map_source:'shared_address'};
        await mapSplit('laList','laMap',[...items,shared,{...shared,단지명:'두번째 단지'}],opt);
        return {empty,restored:!panel.classList.contains('list-only'),coords,hint,
          sharedHint:document.querySelector('#laList .ms-viewport-hint').textContent,
          sharedLabel:opt.label(shared),sharedAddress:opt.summary(shared).sub};
      }finally{plotPins=original.plotPins;window.L=original.L;_ms.laMap=before;}
    });
    assert.deepEqual(mapModes.empty,[true,false,true,'false',false]);
    assert.equal(mapModes.restored,true);
    assert.deepEqual(mapModes.coords,{'1':[37.429,126.987]});
    assert.match(mapModes.hint,/지도 1곳 · 위치 미확인 1곳/);
    assert.match(mapModes.sharedHint,/위치 확인 2개 · 지도 1곳 · 위치 미확인 1곳/);
    assert.match(mapModes.sharedLabel,/공통 주소/);
    assert.match(mapModes.sharedAddress,/부림동/);
    const popupFit=await page.evaluate(()=>{
      const map=document.getElementById('rdCandMap'), panel=document.getElementById('rdSplit');
      panel.classList.remove('list-only');
      const popup=document.createElement('div'),cta=document.createElement('div');
      popup.className='leaflet-popup';
      popup.style.position='absolute';
      popup.innerHTML='<div class="leaflet-popup-content" style="width:301px;margin:14px 21px"><b>같은 주소의 후보</b>'+
        '<button class="btn map-quote">두번째 단지</button>'.repeat(9)+'</div>';
      cta.className='ms-map-cta';
      map.append(popup,cta);
      const el=popup.firstElementChild;
      const result={dimensions:[map.clientWidth,map.clientHeight,el.clientWidth,el.clientHeight,el.scrollHeight],
        fits:el.clientWidth>0&&el.clientWidth+70<=map.clientWidth,
        scroll:el.clientHeight>0&&el.clientHeight+170<=map.clientHeight&&el.scrollHeight>el.clientHeight,
        ctaHidden:getComputedStyle(cta).visibility==='hidden'};
      popup.remove();cta.remove();panel.classList.add('list-only');
      return result;
    });
    assert(popupFit.fits&&popupFit.scroll&&popupFit.ctaHidden,JSON.stringify(popupFit));
    await page.locator('[data-rtab=calc]').click();
    await page.locator('#rdCalc button').click();
    await page.locator('#rvResult').getByText('예상 차익 2억원').waitFor({timeout:3000});
    await page.locator('#rv_cur').fill('123456');
    assert.equal(await page.locator('#rvResult').textContent(),'');
    await page.locator('[data-rtab=zones]').click();
    await page.locator('#rdZoneRows').getByText('첫 정비구역').waitFor({timeout:3000});
    for(const width of [390,1366]){
      await page.setViewportSize({width,height:844});
      for(const tab of ['zones','calc','screener','stages']){
        await page.locator('[data-rtab='+tab+']').click();
        assert(await page.locator('#view-redev').evaluate(v=>v.scrollWidth<=v.clientWidth+1),tab+' overflow at '+width);
      }
    }
    assert.equal(nickPayloads.length,0);
    assert.deepEqual(errors,[]);
    console.log('PASS: Chromium 360/390/620/1280px and 180px reflow, candidate clarity, lazy fetch, history, loan rendering, keyboard toggle, A→B stale race, paged decision notes, quicksale evidence, listing reports and no Nick entry');
  } finally { await browser.close(); }
})().catch(e=>{console.error(e);process.exitCode=1;});
