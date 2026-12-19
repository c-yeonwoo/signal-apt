'use strict';
(() => {
  // Existing account deep links (including password reset) live in the fragment.
  if (location.pathname === '/' && location.hash) {
    location.replace('/login' + location.search + location.hash);
    return;
  }
  const $ = id => document.getElementById(id);
  const make = (tag, text, cls) => {
    const node = document.createElement(tag);
    if (text !== undefined) node.textContent = text;
    if (cls) node.className = cls;
    return node;
  };
  const number = n => n.toLocaleString('ko-KR');
  const price = n => {
    if (n === null) return '표본 부족';
    const eok = Math.floor(n / 10000), rest = n % 10000;
    return [eok ? eok + '억' : '', rest || !eok ? number(rest) + '만' : ''].filter(Boolean).join(' ') + '원';
  };
  const period = d => d.months[0].slice(0,4) + '년 ' + Number(d.months[0].slice(4)) + '월 ~ ' +
    (d.months[2].slice(0,4) === d.months[0].slice(0,4) ? '' : d.months[2].slice(0,4) + '년 ') +
    Number(d.months[2].slice(4)) + '월';
  const dates = d => d.checked_from === d.checked_to ? d.checked_to : d.checked_from + ' ~ ' + d.checked_to;
  const size = r => r.area_min + (r.area_min === r.area_max ? '' : ' ~ ' + r.area_max) + '\u2060㎡';
  const sameName = items => items.length === 2 && items[0].name === items[1].name;
  function labelFor(row, items) {
    if (!sameName(items)) return row.name;
    const prefix = items[0].dong !== items[1].dong ? row.dong :
      items[0].code !== items[1].code ? regionName(row.region) : '단지 ' + (items.indexOf(row) + 1);
    return prefix + ' ' + row.name;
  }
  let area = 84, regions = [], selection = [], current, request, lastQuery = '', focusRow, lastScroll = 0;
  let comparisonRequest, storedMonths = '', searchDelay, lastCap = '', lastOrder = 'volume';
  const selected = id => selection.some(row => row.id === id);
  const regionName = r => r.sido + ' ' + r.name;
  const say = message => { $('live').textContent = message; };
  const choice = group => $(group).querySelector('[aria-pressed=true]')?.value;
  function choose(group, value) {
    for (const button of $(group).children) button.setAttribute('aria-pressed',String(button.value===value));
  }
  for (const n of [3,4,5,6,7,8,9,10,12,15,20,25,30,35,40,50]) {
    $('cap').append(new Option(n+'억 이하',String(n * 10000)));
  }
  async function read(action, args, signal) {
    const response = await fetch('/api/public/v1/' + action + '?' + new URLSearchParams(args),
      {signal, credentials:'omit', cache:'no-store'});
    if (!response.ok) {
      const {detail} = await response.json().catch(() => ({}));
      const error = new Error(detail || 'connection');
      error.wait = Number(response.headers.get('Retry-After')) || 0;
      throw error;
    }
    return response.json();
  }
  function trouble(error) {
    if (error.message === 'incomplete_period') return '세 달치 거래를 모두 확인할 수 없어요. 다른 지역을 선택해 주세요.';
    if (error.message === 'invalid_query') return '거래 자료가 바뀌었을 수 있어요. 목록에서 단지를 다시 선택해 주세요.';
    if (error.wait) return '조회가 몰렸어요. ' + error.wait + '초 뒤에 다시 시도해 주세요.';
    return '거래 자료를 불러오지 못했어요. 잠시 후 다시 시도해 주세요.';
  }
  function fail(message) {
    $('loading').hidden = $('explorer').hidden = $('dock').hidden = true;
    $('failure').hidden = false;
    $('failureTitle').textContent = '실거래 확인 대기';
    $('failureMessage').textContent = message;
  }
  function setDistricts() {
    const list = regions.filter(r => r.sido === choice('sido'));
    $('district').replaceChildren(...list.map(r => new Option(r.name + (r.available ? '' : ' · 자료 대기'), r.code)));
    $('district').value = (list.find(r => r.available) || list[0]).code;
    $('district').disabled = false;
  }
  async function start() {
    $('failure').hidden = true;
    $('loading').hidden = false;
    try {
      const data = await read('regions', {});
      regions = data.regions;
      const first = regions.find(r => r.available);
      if (!first) return fail('비교할 기간의 자료를 준비하고 있어요. 잠시 후 다시 확인해 주세요.');
      const provinces = [...new Set(regions.map(r => r.sido))];
      const order = ['서울','경기','인천'];
      const rank = s => order.includes(s) ? order.indexOf(s) : order.length;
      $('sido').replaceChildren(...provinces.sort((a,b)=>rank(a)-rank(b)).map(s => {
        const button = make('button',s);
        button.type = 'button';
        button.value = s;
        button.onclick = () => {
          if (choice('sido')===s) return;
          choose('sido',s);
          setDistricts();
          load(1,true);
        };
        return button;
      }));
      choose('sido',first.sido);
      setDistricts();
      await load();
    } catch (error) { fail(trouble(error)); }
  }

  function svg(tag, attrs) {
    const el = document.createElementNS('http://www.w3.org/2000/svg', tag);
    for (const [key, value] of Object.entries(attrs)) el.setAttribute(key, value);
    return el;
  }
  function chart(d) {
    $('trendTitle').textContent = regionName(d.region) + ' 거래 흐름';
    $('period').textContent = period(d) + ' · 전용 ' + d.area + '㎡형';
    $('evidence').textContent = '자료 확인일 ' + dates(d) + ' · ' + d.area + '㎡ 이상 ' + (d.area+1) + '㎡ 미만';
    $('notice').textContent = d.dated ? '자료 확인 '+dates(d)+' · 일부 월 갱신 대기' : '';
    $('marketTotals').replaceChildren();
    if (d.monthly.every(m=>m.count===0)) {
      $('chart').replaceChildren(make('strong','세 달간 확인된 중개거래가 없어요.'),
        make('p','다른 면적이나 인근 지역을 살펴보세요.','muted'));
      $('interpretation').replaceChildren();
      return;
    }
    const total = make('div');
    total.append(make('span','3개월 매매 중앙값','muted'),make('strong',price(d.total.median)));
    const sales = make('div');
    sales.append(make('span','중개거래','muted'),make('strong',number(d.total.count)+'건'));
    $('marketTotals').append(total,sales);
    const rows = d.monthly, values = rows.map(r => r.median).filter(n => n !== null);
    const min = Math.min(...values), max = Math.max(...values);
    const peak = Math.max(1,...rows.map(r => r.count));
    const plot = svg('svg', {viewBox:'0 0 300 116', 'aria-hidden':'true', preserveAspectRatio:'none'});
    const x = i => i * 100 + 50;
    // A small difference in the median should not fill the entire price plot.
    const span = values.length ? Math.max(max - min, max * .1) : 1;
    const y = p => 29 - 37 * (p - (max + min) / 2) / span;
    for (const level of [12, 48, 115])
      plot.append(svg('line', {x1:0,x2:300,y1:level,y2:level,class:'gridline'}));
    rows.forEach((r,i) => {
      const h = r.count / peak * 45;
      plot.append(svg('rect', {x:x(i)-18,y:115-h,width:36,height:h,rx:3,class:'volume'}));
      if (r.median === null) return;
      if (i > 0 && rows[i-1].median !== null)
        plot.append(svg('line', {x1:x(i-1),x2:x(i),y1:y(rows[i-1].median),y2:y(r.median),class:'price'}));
    });
    rows.forEach((r,i) => {
      if (r.median !== null) plot.append(svg('circle', {cx:x(i),cy:y(r.median),r:4,class:'point'}));
    });
    const legend = make('div',undefined,'legend');
    legend.append(make('span','매매 중앙값'),make('span','거래량'));
    const dataRow = (cls, format) => {
      const out = make('div', undefined, 'months ' + cls);
      for (const r of rows) out.append(make('span', format(r)));
      return out;
    };
    $('chart').replaceChildren(legend, dataRow('amounts',r => r.count ? price(r.median) : '거래 없음'),plot,
      dataRow('counts',r => number(r.count) + '건'), dataRow('labels',r => Number(r.month.slice(4)) + '월'));
    const a = rows[0], b = rows[2];
    const change = (label, value, unit) => {
      const line = make('span', label+' ');
      const direction = value > 0 ? 'up' : value < 0 ? 'down' : 'flat';
      const text = value === null ? '월 10건 미만' : value === 0 ? '변화 없음' :
        (value>0?'+':'−') + unit(Math.abs(value));
      line.append(make('b',text,direction));
      return line;
    };
    const comparison = make('span',Number(b.month.slice(4))+'월 · '+Number(a.month.slice(4))+'월 대비','muted');
    const diff = a.median === null || b.median === null ? null : b.median-a.median;
    $('interpretation').replaceChildren(comparison,change('중앙값',diff,price),change('거래량',b.count-a.count,n=>number(n)+'건'));
  }

  function report(row, trend) {
    const panel = make('div',undefined,'report');
    panel.id = 'report-'+row.id;
    panel.hidden = true;
    const title = make('div',undefined,'reportTitle');
    title.append(make('strong','전용 '+trend.area+'㎡형 실거래'),make('span',period(trend),'muted'));
    const summary = row.count < 3 ? row.count+'건만 거래돼 가격을 비교하기 어려워요.' :
      '거래 범위 '+price(row.low)+' ~ '+price(row.high);
    panel.append(title);
    if (row.median !== null && trend.total?.median != null) {
      const diff = row.median - trend.total.median;
      const note = make('p',trend.region.name+' 중앙값 '+price(trend.total.median));
      note.append(make('strong',diff ? '보다 '+price(Math.abs(diff))+(diff>0?' 높아요.':' 낮아요.') : '과 같아요.'));
      panel.append(note);
    }
    panel.append(make('p',summary,'muted'));
    const months = make('div',undefined,'reportMonths');
    for (const m of row.monthly || []) {
      const cell = make('div');
      cell.append(make('span',Number(m.month.slice(4))+'월 · '+m.count+'건','muted'),
        make('strong',m.count ? price(m.median) : '거래 없음'));
      months.append(cell);
    }
    panel.append(months,make('p','최근 계약 '+row.last_date.replaceAll('-','.')+' · 전용 '+size(row),'muted'));
    const hint = row.count < 5 ? '거래가 적어 한두 건의 영향이 커요. 더 긴 기간의 거래도 확인하세요.' :
      '가격 차이를 해석할 때는 거래된 집의 층과 평면을 확인하세요.';
    panel.append(make('p',(row.monthly?.some(m=>m.count>0&&m.count<3)?'월별 중앙값은 3건부터 표시해요. ':'')+hint,'muted'));
    return panel;
  }
  function tile(row, trend) {
    const entry = make('div',undefined,'entry');
    const open = make('button',undefined,'overview');
    open.type = 'button';
    open.setAttribute('aria-expanded','false');
    const button = make('button',undefined,'row');
    button.type = 'button';
    button.setAttribute('aria-label',row.dong+' '+row.name+' 비교 선택');
    button.dataset.id = row.id;
    const label = make('span',undefined,'name');
    const areaLabel = row.area_min === row.area_max ? size(row) : Math.floor(row.area_min) + '㎡형';
    label.append(make('strong',row.name),make('span',row.dong + ' · ' + areaLabel,'muted'));
    const indicator = make('span',undefined,'indicator');
    indicator.setAttribute('aria-hidden','true');
    open.append(label,make('span',row.count+'건','count'),make('strong',price(row.median),'amount'));
    let panel;
    open.onclick = () => {
      if (!panel) {
        panel = report(row,trend);
        open.setAttribute('aria-controls',panel.id);
        entry.append(panel);
      }
      const showing = panel.hidden;
      const other = $('results').querySelector('.overview[aria-expanded=true]');
      if (other && other !== open) {
        other.setAttribute('aria-expanded','false');
        $(other.getAttribute('aria-controls')).hidden = true;
      }
      panel.hidden = !showing;
      open.setAttribute('aria-expanded',String(showing));
      if (showing) {
        const height = innerHeight - $('dock').offsetHeight;
        (entry.offsetHeight <= height ? entry : open).scrollIntoView({block:'nearest'});
      }
    };
    button.append(indicator);
    button.onclick = () => {
      if (selected(row.id)) selection = selection.filter(r => r.id !== row.id);
      else if (selection.length < 2) {
        selection.push({...row, region:current.region});
        focusRow = button;
      } else {
        say('먼저 선택한 단지 하나를 해제해 주세요.');
        $('compare').focus();
        return;
      }
      renderTray();
    };
    entry.append(open,button);
    return entry;
  }
  function renderTray() {
    for (const btn of $('results').querySelectorAll('button[data-id]')) {
      btn.setAttribute('aria-pressed',String(selected(btn.dataset.id)));
      btn.disabled = selection.length === 2 && !selected(btn.dataset.id);
    }
    $('chosen').replaceChildren();
    for (const row of selection) {
      const remove = make('button');
      remove.append(make('span',labelFor(row,selection)));
      remove.setAttribute('aria-label',regionName(row.region)+' '+row.dong+' '+row.name+' 비교에서 빼기');
      remove.onclick = () => {
        selection = selection.filter(r => r.id !== row.id);
        renderTray();
        const candidate = [...$('results').querySelectorAll('[data-id]')].find(b => b.dataset.id === row.id);
        (candidate || $('chosen').firstElementChild || $('query')).focus({preventScroll:true});
      };
      $('chosen').append(remove);
    }
    $('compare').disabled = selection.length !== 2;
    $('compare').textContent = selection.length === 2 ? '두 단지 비교' : '한 곳 더 선택';
    $('dock').hidden = selection.length === 0 || !$('comparison').hidden;
    document.body.classList.toggle('selecting',!$('dock').hidden);
    say('비교 단지 '+selection.length+'곳 선택');
  }

  async function load(page=1, clear=false) {
    clearTimeout(searchDelay);
    request?.abort();
    const controller = request = new AbortController();
    if (clear) $('query').value = '';
    const query = $('query').value.trim();
    const code = $('district').value;
    const changing = $('explorer').hidden || current?.region.code !== code || current?.area !== area;
    $('failure').hidden = true;
    $('loading').hidden = !changing;
    if (changing) {
      $('dock').hidden = true;
      $('explorer').hidden = true;
      $('notice').textContent = '';
    }
    $('results').setAttribute('aria-busy','true');
    $('results').inert = true;
    if (!changing) say('거래 단지를 확인하고 있어요.');
    $('more').disabled = true;
    try {
      const args = {code,area,page,query,order:choice('order')};
      if ($('cap').value) args.max_price = $('cap').value;
      const d = await read('complexes',args,controller.signal);
      if (controller !== request || controller.signal.aborted) return;
      if (storedMonths && storedMonths !== d.months.join()) {
        selection = [];
        if (page > 1) return load();
      }
      if (page>1 && current?.revision !== d.revision) return load();
      storedMonths = d.months.join();
      current = d;
      lastQuery = query;
      lastCap = args.max_price || '';
      lastOrder = args.order;
      $('limitNote').hidden = !args.max_price;
      chart(d);
      $('matches').textContent = number(d.matches)+'곳';
      $('explorer').hidden = false;
      $('loading').hidden = true;
      const list = $('results');
      if (page === 1) list.replaceChildren();
      const first = d.items.map(r=>tile(r,d));
      list.append(...first);
      if (!d.matches) {
        const empty = make('div', undefined,'empty');
        empty.append(make('p',args.max_price ? '선택한 상한 안에서 중앙값을 확인할 수 있는 단지가 없어요.' :
          query ? '이 지역과 면적에서 일치하는 단지를 찾지 못했어요.' :
          '이 면적에서 단지별로 확인할 수 있는 거래가 없어요.'));
        const reset = make('button',args.max_price ? '전체 가격 보기' : query ? '검색어 지우기' : '다른 면적 보기');
        reset.onclick = () => {
          if (args.max_price) { $('cap').value=''; load(); }
          else if (query) load(1,true);
          else document.querySelector('[data-area][aria-pressed="false"]').click();
        };
        empty.append(reset);
        list.replaceChildren(empty);
      }
      $('more').hidden = !d.has_more;
      $('more').textContent = '단지 더 보기 (' + list.querySelectorAll('[data-id]').length + '/' + d.matches + ')';
      renderTray();
      list.inert = false;
      if (page > 1) first[0]?.querySelector('.overview').focus();
      say('거래 단지 '+d.matches+'곳');
    } catch (error) {
      if (controller === request && !controller.signal.aborted) fail(trouble(error));
    } finally {
      if (controller === request) {
        $('results').inert = false;
        $('results').setAttribute('aria-busy','false');
        $('more').disabled = false;
      }
    }
  }

  function compareTable(d) {
    const [a,b] = d.items;
    const table = make('table');
    const heading = table.createTHead().insertRow();
    heading.append(make('th','항목'));
    for (const r of d.items) {
      const th = make('th');
      th.scope = 'col';
      th.append(make('strong',labelFor(r,d.items)),make('span',regionName(r.region)+' '+r.dong,'muted'));
      heading.append(th);
    }
    const body = table.createTBody();
    const row = (label,format) => {
      const line = body.insertRow(), th = make('th',label);
      th.scope='row';
      line.append(th,make('td',format(a)),make('td',format(b)));
    };
    row('매매 중앙값',r => price(r.median));
    row('거래량',r => r.count+'건');
    row('표본',r => r.count < 3 ? '3건 미만 · 가격 보류' : r.count < 5 ? '3~4건 · 적음' : '5건 이상');
    row('거래 범위',r => r.low === null ? '표본 부족' : price(r.low)+' ~ '+price(r.high));
    row('전용면적',size);
    row('최근 거래일',r => r.last_date.replaceAll('-','.'));
    row('자료 확인일',dates);
    const summary = d.difference === null ? '3건 미만인 단지가 있어 가격 차이를 표시하지 않았어요.' :
      d.difference === 0 ? '두 단지의 매매 중앙값이 같아요.' :
      labelFor(d.difference > 0 ? b : a,d.items) + '의 매매 중앙값이 ' + price(Math.abs(d.difference)) + ' 더 높아요.';
    const evidence = a.count === b.count ? '두 단지 모두 '+a.count+'건이 거래됐어요.' :
      labelFor(a.count>b.count?a:b,d.items)+'의 거래가 '+Math.abs(a.count-b.count)+'건 더 많아요.';
    const next = Math.min(a.count,b.count)<5 ? '표본이 적은 단지는 기간을 넓혀 추가 거래를 확인하세요.' :
      a.high < b.low || b.high < a.low ? '두 단지의 거래 가격 범위는 겹치지 않아요.' :
      '두 단지의 거래 가격 범위가 겹쳐요. 같은 층과 평면끼리 한 번 더 비교하세요.';
    const brief = make('div',undefined,'summary');
    brief.append(make('p',summary),make('p',evidence,'summaryDetail'));
    $('comparisonBody').replaceChildren(make('p',period(d)+' · 전용 '+d.area+'㎡형 중개거래','muted'),
      brief,table,
      make('p',next,'nextCheck'),
      make('p','거래량은 이 기간에 계약한 중개거래 건수예요. 확인된 해제 거래는 제외했어요. 표본이 적거나 층·향·평면이 다르면 가격 차이가 달라질 수 있어요.','muted'));
    if (d.items.some(r=>r.dated)) $('comparisonBody').append(make('p','일부 월은 갱신 대기 중입니다. 자료 확인일을 확인해 주세요.','caution'));
  }
  function backToList() {
    comparisonRequest?.abort();
    $('query').value = lastQuery;
    $('cap').value = lastCap;
    choose('order',lastOrder);
    $('comparison').hidden = true;
    $('explorer').hidden = false;
    document.querySelector('.toolbar').hidden = false;
    $('notice').hidden = false;
    renderTray();
    if (focusRow?.isConnected) focusRow.focus({preventScroll:true});
    else $('query').focus({preventScroll:true});
    window.scrollTo(0,lastScroll);
  }
  async function compare() {
    if (selection.length !== 2) return;
    clearTimeout(searchDelay);
    request?.abort();
    $('loading').hidden = $('failure').hidden = true;
    $('results').inert = false;
    $('results').setAttribute('aria-busy','false');
    $('more').disabled = false;
    lastScroll = window.scrollY;
    $('explorer').hidden = $('notice').hidden = document.querySelector('.toolbar').hidden = true;
    $('comparison').hidden = false;
    renderTray();
    if (!history.state?.compare) history.pushState({compare:true},'');
    window.scrollTo(0,0);
    $('compareTitle').focus({preventScroll:true});
    const loading = make('div', undefined, 'placeholder lines');
    loading.setAttribute('role','status');
    loading.append(make('span','두 단지의 거래를 확인하고 있어요…','sr'), make('i'),make('i'),make('i'),make('i'));
    $('comparisonBody').replaceChildren(loading);
    const controller = comparisonRequest = new AbortController();
    try {
      const d = await read('compare',{area,first:selection[0].id,second:selection[1].id},controller.signal);
      if (!controller.signal.aborted) compareTable(d);
    } catch(error) {
      if (!controller.signal.aborted) $('comparisonBody').replaceChildren(make('p',trouble(error),'caution'));
    }
  }
  $('district').onchange = () => load(1,true);
  $('jumpList').onclick = () => {
    $('listTitle').focus({preventScroll:true});
    $('listTitle').scrollIntoView({block:'start'});
  };
  $('cap').onchange = () => load();
  for (const button of $('order').children) {
    button.value = button.dataset.order;
    button.onclick = () => {
      if (choice('order') === button.value) return;
      choose('order',button.value);
      load();
    };
  }
  document.querySelectorAll('[data-area]').forEach(btn => {
    btn.onclick = () => {
      if (area === Number(btn.dataset.area)) return;
      area = Number(btn.dataset.area);
      selection = [];
      renderTray();
      document.querySelectorAll('[data-area]').forEach(b => b.setAttribute('aria-pressed',String(b===btn)));
      if (!$('district').disabled && $('district').value) load(1,true);
    };
  });
  $('searchForm').onsubmit = event => {event.preventDefault();load();};
  $('query').oninput = event => {
    clearTimeout(searchDelay);
    if (!event.isComposing) searchDelay = setTimeout(()=>load(),350);
  };
  $('more').onclick = () => $('query').value.trim() === lastQuery ? load(current.page+1) : load();
  $('retry').onclick = () => $('district').value && !$('district').disabled ? load() : start();
  $('compare').onclick = compare;
  $('back').onclick = () => history.back();
  window.addEventListener('popstate',event=>{
    if (event.state?.compare && selection.length === 2) compare();
    else if (!$('comparison').hidden) backToList();
  });
  if (history.state?.compare) history.replaceState(null,'');
  start();
})();
