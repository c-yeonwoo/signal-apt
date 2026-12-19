// Guest shell and history must work without a session, member API or third-party assets.
const assert = require('node:assert/strict');
const path = require('node:path');

module.exports = async function guestExplorer(browser) {
  const page = await browser.newPage({viewport:{width:390,height:844},locale:'ko-KR'});
  page.setDefaultTimeout(5000);
  const errors = [], requests = [];
  const regions = [
    {sido:'서울',name:'강남구',code:'11680',available:true},
    {sido:'서울',name:'강동구',code:'11740',available:false},
    {sido:'경기',name:'용인시 수지구',code:'41465',available:true},
  ];
  const months = ['202608','202609','202610'];
  const monthly = months.map((month,i)=>({month,count:[10,2,13][i],median:[90000,null,92000][i]}));
  const meta = {months,monthly,total:{count:25,median:91000},checked_from:'2026-12-12',checked_to:'2026-12-18',dated:true};
  const rows = regions.map((region,i)=>({
    ...meta,region,code:region.code,id:region.code+':'+region.code+'-111',name:'한빛',dong:['대치동','천호동','동천동'][i],
    area_min:84.9231,area_max:84.9984,median:80000+10000*i,low:75000,high:111000,count:5,last_date:'2026-10-15'
  }));
  rows.push({...rows[0],id:'11680:11680-222',name:'가을',count:1,low:null,high:null,median:null},
            {...rows[0],id:'11680:11680-333',name:'푸른마을',count:3});
  for (const row of rows) {
    row.monthly = months.map((month,i)=>{
      const count = [Number(row.count>3)*2,0,Math.min(3,row.count)][i];
      return {month,count,median:count>=3 ? row.median : null};
    });
  }
  let resolveSlow, resolveRetry, noData = false, searchFailure = true;
  const slow = new Promise(resolve=>{resolveSlow=resolve;});
  const retry = new Promise(resolve=>{resolveRetry=resolve;});
  let unavailable = true;
  page.on('pageerror',e=>errors.push(String(e)));
  await page.context().addCookies([{name:'session',value:'must-not-forward',url:'https://guest.test'}]);
  await page.route('**/*',async route=>{
    const req = route.request();
    const {origin,pathname,searchParams:q} = new URL(req.url());
    if (origin === 'https://guest.test') {
      if (pathname === '/login') return route.fulfill({contentType:'text/html',body:'Login'});
      const file = {'/':'explore.html','/explore':'explore.html','/assets/explore.js':'explore.js','/assets/explore.css':'explore.css'}[pathname];
      if (file) return route.fulfill({path:path.join(__dirname,'../src/realty_signal/web',file)});
      if (pathname.startsWith('/api/public/v1/')) {
        if (req.method() !== 'GET' || (await req.allHeaders()).cookie) errors.push('unexpected authenticated/write request');
        requests.push(pathname);
        const area = Number(q.get('area'));
        if (pathname.endsWith('/regions')) return route.fulfill({json:{regions:noData ? regions.map(r=>({...r,available:false})) : regions,months}});
        if (pathname.endsWith('/complexes')) {
          const code = q.get('code'), query = q.get('query'), n = Number(q.get('page'));
          if (query === '지연') await slow;
          if (query === '한빛') {
            if (searchFailure) {
              searchFailure = false;
              return route.fulfill({status:429,headers:{'Retry-After':'3'},json:{detail:'rate_limited'}});
            }
            await retry;
          }
          if (code === '11740' && unavailable) {
            unavailable = false;
            return route.fulfill({status:503,json:{detail:'incomplete_period'}});
          }
          const matches = rows.filter(r=>r.code === code && (!query || r.name.includes(query))
            && (!q.has('max_price') || (r.median!==null && r.median<=Number(q.get('max_price')))));
          if (q.get('order')==='price') matches.sort((a,b)=>(a.median??Infinity)-(b.median??Infinity));
          const items = area === 59 ? [] : matches.slice(2*(n-1),2*n);
          return route.fulfill({json:{...meta,region:regions.find(r=>r.code===code),area,page:n,
            items,matches:area===59?0:matches.length,has_more:area===84 && matches.length>2*n}});
        }
        if (pathname.endsWith('/compare')) {
          const items = ['first','second'].map(k=>rows.find(r=>r.id===q.get(k)));
          const difference = items.some(r=>r.count<3) ? null : items[1].median-items[0].median;
          return route.fulfill({json:{...meta,area,items,difference}});
        }
      }
    }
    errors.push(pathname);
    return route.abort();
  });
  const by = css=>page.locator(css);
  const fit = async()=>assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
  try {
    await page.goto('https://guest.test/');
    await by('.row').first().waitFor();
    assert.equal(await by('.login').getAttribute('href'),'/login');
    assert.equal(await by('#chart .point').count(),2);
    assert.equal(await by('#chart .price').count(),0); // never interpolate over a missing month
    assert.match(await by('#notice').innerText(),/갱신 대기/);
    assert.match(await by('#marketTotals').innerText(),/9억 1,000만원.*25건/s);
    assert.match(await by('#interpretation').innerText(),/[+]2,000만원.*[+]3건/s);
    assert.equal(await by('#sido [aria-pressed=true]').innerText(),'서울');
    assert.equal(await by('#order button').count(),3);
    assert.ok(await by('.controls button,#order button,#district,#cap,#query').evaluateAll(
      controls=>controls.every(el=>el.getBoundingClientRect().height>=48)));
    await by('#jumpList').click();
    assert.ok(await by('#listTitle').evaluate(el=>el===document.activeElement));
    const reports = by('.overview');
    await reports.first().press('Enter');
    assert.equal(await by('.report:visible').count(),1);
    assert.equal(await by('.report:visible .reportMonths strong').count(),3);
    assert.deepEqual(await by('.report:visible .reportMonths strong').allTextContents(),['표본 부족','거래 없음','8억원']);
    assert.match(await by('.report:visible').innerText(),/1억 1,000만원 낮아요/);
    assert.equal(await by('#chosen button').count(),0);
    await reports.nth(1).click();
    assert.equal(await by('.report:visible').count(),1);
    assert.match(await by('.report:visible').innerText(),/1건만/);
    for (const width of [320,390,768,1366]) {
      await page.setViewportSize({width,height:800});
      await fit();
    }
    await reports.nth(1).click();
    assert.equal(await by('.report:visible').count(),0);
    await by('#cap').selectOption('70000');
    await by('.empty button').filter({hasText:'전체 가격'}).click();
    await by('#matches').filter({hasText:'3곳'}).waitFor();
    await by('#cap').selectOption('80000');
    await by('#matches').filter({hasText:'2곳'}).waitFor();
    assert.ok(await by('#limitNote').isVisible());
    const priceRequest = page.waitForRequest(req=>new URL(req.url()).searchParams.get('order')==='price');
    await by('[data-order=price]').click();
    assert.equal(new URL((await priceRequest).url()).searchParams.get('max_price'),'80000');
    await by('[data-order=volume]').click();
    await by('#cap').selectOption('');
    await by('#matches').filter({hasText:'3곳'}).waitFor();
    await page.setViewportSize({width:390,height:844});
    await by('#more').click();
    await by('.row').nth(2).waitFor();
    await by('.row').first().press('Space');
    assert.ok(await by('#compare').isDisabled());
    await by('.row').nth(1).click();
    assert.ok(await by('.row').nth(2).isDisabled());
    await by('#compare').click();
    await by('table').waitFor();
    assert.match(await by('.summary').innerText(),/3건 미만/);
    assert.match(await by('table').innerText(),/표본 부족/);
    await page.goBack();
    await by('#chosen button').last().click();
    assert.equal(await by('#chosen button').count(),1);
    await by('#query').fill('없음');
    await by('.empty button').click();
    await by('.row').first().waitFor();
    assert.equal(await by('#query').inputValue(),'');
    const started = page.waitForRequest(req=>new URL(req.url()).searchParams.get('query')==='지연');
    await by('#query').fill('지연');
    await by('#query').press('Enter');
    await started;
    await by('#sido').getByRole('button',{name:'경기'}).click();
    await page.getByText('경기 용인시 수지구 거래 흐름').waitFor();
    resolveSlow();
    await by('.row').first().click();
    await by('#compare').click();
    await by('table').waitFor();
    assert.match(await by('.summary').innerText(),/동천동 한빛.*2억원/);
    assert.equal(await by('table td').first().evaluate(el=>getComputedStyle(el).textAlign),'right');
    assert.match(await by('#comparisonBody').innerText(),/기간에 계약한 중개거래/);
    assert.match(await by('table').innerText(),/대치동/);
    for (const width of [320,390,768,1366]) {
      await page.setViewportSize({width,height:800});
      await fit();
    }
    await by('#back').click();
    await by('#explorer').waitFor();
    await page.emulateMedia({forcedColors:'active'});
    assert.equal(await by('#district').evaluate(el=>getComputedStyle(el).appearance),'auto');
    await by('[data-area="59"]').focus();
    await page.keyboard.press('Tab');
    assert.equal(await by('[data-area="84"]:focus-visible').evaluate(el=>getComputedStyle(el).outlineOffset),'3px');
    await page.emulateMedia({forcedColors:'none'});
    await page.goForward();
    await by('table').waitFor();
    await page.goBack();
    await by('[data-area="59"]').click();
    await by('.empty button').waitFor();
    assert.ok(await by('#dock').isHidden());
    await by('.empty button').click();
    await by('.row').first().waitFor();
    await by('#sido').getByRole('button',{name:'서울'}).click();
    await by('#district').selectOption('11740');
    await by('#failure').waitFor();
    assert.match(await by('#failureMessage').innerText(),/세 달치/);
    assert.ok(await by('#explorer').isHidden());
    await by('#retry').click();
    await page.getByText('서울 강동구 거래 흐름').waitFor();
    await by('#query').fill('한빛');
    await by('#failure').waitFor();
    assert.match(await by('#failureMessage').innerText(),/3초/);
    await by('#retry').click();
    await by('#loading').waitFor();
    resolveRetry();
    await by('.row').first().waitFor();
    await fit();
    assert.ok(await page.evaluate(()=>!localStorage.length && !sessionStorage.length));
    const calls = requests.length;
    await page.goto('https://guest.test/explore');
    await by('.row').first().waitFor();
    assert.ok(await by('#dock').isHidden());
    await by('.login').click();
    await page.waitForURL('**/login');
    await page.goto('https://guest.test/#reset=synthetic');
    await page.waitForURL('**/login#reset=synthetic');
    assert.equal(requests.length,calls+2);
    noData = true;
    await page.goto('https://guest.test/explore');
    await by('#failure').waitFor();
    await by('[data-area="59"]').click();
    assert.match(await by('#failureMessage').innerText(),/준비하고/);
    assert.ok(await by('#failure').isVisible());
    assert.equal(requests.length,calls+3);
    assert.deepEqual(errors,[]);
  } finally {
    resolveSlow();
    resolveRetry();
    await page.close();
  }
};
