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
  let comparisonRequest, storedMonths = '', searchDelay;
  const selected = id => selection.some(row => row.id === id);
  const regionName = r => r.sido + ' ' + r.name;
  const say = message => { $('live').textContent = message; };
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
    const list = regions.filter(r => r.sido === $('sido').value);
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
      $('sido').replaceChildren(...[...new Set(regions.map(r => r.sido))].map(s => new Option(s,s)));
      $('sido').value = first.sido;
      $('sido').disabled = false;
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
    const rows = d.monthly, values = rows.map(r => r.median).filter(n => n !== null);
    const min = Math.min(...values), max = Math.max(...values);
    const peak = Math.max(1,...rows.map(r => r.count));
    const plot = svg('svg', {viewBox:'0 0 300 116', 'aria-hidden':'true', preserveAspectRatio:'none'});
    const x = i => i * 100 + 50;
    // A small difference in the median should not fill the entire price plot.
    const span = Math.max(max - min, max * .1);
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
    $('chart').replaceChildren(legend, dataRow('amounts',r => price(r.median)),plot,
      dataRow('counts',r => number(r.count) + '건'), dataRow('labels',r => Number(r.month.slice(4)) + '월'));
    const a = rows[0], b = rows[2];
    const change = (value, unit) => value === 0 ? '변화 없음' : unit(Math.abs(value)) + (value > 0 ? ' 증가' : ' 감소');
    const comparison = make('strong',Number(a.month.slice(4)) + '월 대비 ' + Number(b.month.slice(4)) + '월');
    const diff = a.median === null || b.median === null ? '가격 비교 보류' :
      '중앙값 ' + change(b.median-a.median,price);
    $('interpretation').replaceChildren(comparison,make('span', diff), make('span','거래량 ' + change(b.count-a.count,n=>n+'건')));
    const detail = make('p','자료 확인일 ' + dates(d) + ' · ' + d.area + '㎡ 이상 ' + (d.area+1) + '㎡ 미만');
    $('evidence').replaceChildren(detail);
    $('notice').textContent = d.dated ? '자료 확인 '+dates(d)+' · 일부 월 갱신 대기' : '';
  }

  function tile(row) {
    const button = make('button',undefined,'row');
    button.type = 'button';
    button.dataset.id = row.id;
    const label = make('span',undefined,'name');
    const areaLabel = row.area_min === row.area_max ? size(row) : Math.floor(row.area_min) + '㎡형';
    label.append(make('strong',row.name),make('span',row.dong + ' · ' + areaLabel,'muted'));
    const indicator = make('span',undefined,'indicator');
    indicator.setAttribute('aria-hidden','true');
    button.append(label, make('span',row.count + '건','count'),make('strong',price(row.median),'amount'),indicator);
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
    return button;
  }
  function renderTray() {
    for (const btn of $('results').querySelectorAll('button[data-id]')) {
      btn.setAttribute('aria-pressed',String(selected(btn.dataset.id)));
      btn.disabled = selection.length === 2 && !selected(btn.dataset.id);
    }
    $('chosen').replaceChildren();
    for (const row of selection) {
      const remove = make('button',labelFor(row,selection));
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
    $('more').disabled = true;
    try {
      const d = await read('complexes',{code,area,page,query},controller.signal);
      if (controller !== request || controller.signal.aborted) return;
      if (storedMonths && storedMonths !== d.months.join()) {
        selection = [];
        if (page > 1) return load();
      }
      storedMonths = d.months.join();
      current = d;
      lastQuery = query;
      chart(d);
      $('matches').textContent = number(d.matches)+'곳';
      $('explorer').hidden = false;
      $('loading').hidden = true;
      const list = $('results');
      if (page === 1) list.replaceChildren();
      const first = d.items.map(tile);
      list.append(...first);
      if (!d.matches) {
        const empty = make('div', undefined,'empty');
        empty.append(make('p',query ? '이 지역과 면적에서 일치하는 단지를 찾지 못했어요.' :
          '이 면적에서 단지별로 확인할 수 있는 거래가 없어요.'));
        const reset = make('button',query ? '검색어 지우기' : '다른 면적 보기');
        reset.onclick = () => query ? load(1,true) : document.querySelector('[data-area][aria-pressed="false"]').click();
        empty.append(reset);
        list.replaceChildren(empty);
      }
      $('more').hidden = !d.has_more;
      $('more').textContent = '단지 더 보기 (' + list.querySelectorAll('[data-id]').length + '/' + d.matches + ')';
      renderTray();
      list.inert = false;
      if (page > 1) first[0]?.focus();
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
    $('comparisonBody').replaceChildren(make('p',period(d)+' · 전용 '+d.area+'㎡형 중개거래','muted'),
      make('p',summary,'summary'),table,
      make('p','거래량은 이 기간에 계약한 중개거래 건수예요. 확인된 해제 거래는 제외했어요. 표본이 적거나 층·향·평면이 다르면 가격 차이가 달라질 수 있어요.','muted'));
    if (d.items.some(r=>r.dated)) $('comparisonBody').append(make('p','일부 월은 갱신 대기 중입니다. 자료 확인일을 확인해 주세요.','caution'));
  }
  function backToList() {
    comparisonRequest?.abort();
    $('query').value = lastQuery;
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
    $('comparisonBody').replaceChildren(make('p','두 단지의 거래를 확인하고 있어요…'));
    const controller = comparisonRequest = new AbortController();
    try {
      const d = await read('compare',{area,first:selection[0].id,second:selection[1].id},controller.signal);
      if (!controller.signal.aborted) compareTable(d);
    } catch(error) {
      if (!controller.signal.aborted) $('comparisonBody').replaceChildren(make('p',trouble(error),'caution'));
    }
  }
  $('sido').onchange = () => {setDistricts();load(1,true);};
  $('district').onchange = () => load(1,true);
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
