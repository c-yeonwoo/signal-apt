/* Explainable market reports and user-led discovery. No automatic LLM calls. */
(() => {
  'use strict';
  const esc = value => String(value ?? '').replace(/[&<>"']/g, ch =>
    ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[ch]));
  const money = value => Number.isFinite(Number(value)) && Number(value)>0
    ? formatManwon(value) : '가격 미확인';
  const gapMoney = value => formatManwon(value);
  const enabled = name => window._featureFlags?.[name] !== false;
  const risks = {
    sale_weeks_incomplete:'최근 주간 가격 4주가 이어지지 않습니다',
    market_inputs_missing:'전세수급 또는 매수심리 자료가 없습니다',
    market_inputs_stale:'전세수급 또는 매수심리 기준일이 다릅니다',
    market_inputs_mismatch:'표시된 수급 수치가 같은 날짜의 원본 자료와 다릅니다',
    region_identity_ambiguous:'동명이 지역의 코드 매핑을 확인해야 합니다',
    region_boundary_obsolete:'행정구역 개편 전 자료라 현재 지역의 매수·매도 판정에 사용할 수 없습니다',
    source_stale:'다음 KB 발표분을 확인하지 못해 현재 판정을 보류합니다',
    price_direction_conflict:'매수 신호와 최근 가격 하락이 충돌합니다',
    grade_rule_mismatch:'저장된 매수 등급과 세 조건의 충족 개수가 맞지 않습니다',
  };
  const historicalGrades = {
    STRONG_BUY:'강력매수', BUY:'매수', WATCH:'관망', NEUTRAL:'중립',
    SELL_RISK:'매도주의', SELL:'매도',
  };
  const riskLabel = code => Object.hasOwn(risks, code) ? risks[code] : '확인되지 않은 보류 사유가 있습니다';
  const historicalGradeLabel = code => Object.hasOwn(historicalGrades, code) ? historicalGrades[code] : '표시 불가';
  let listingGeneration = 0, regionGeneration = 0, discoveryGeneration = 0, discoveryRegionGeneration = 0;
  let discoveryReturn = null;
  let reportReturnFocus = null;
  let noteSubject = null, editingNote = null, notesCache = [];
  let noteList = {generation:0, next_cursor:null, loading:false};
  let savedReportList = {key:null, items:[], next_cursor:null, policy:null};
  const tradeEnrichmentAttempted = new Set();

  async function json(url, options) {
    const response = !options && typeof readDuringDeploy === 'function'
      ? await readDuringDeploy(url) : await fetch(url, options);
    if (!response.ok) {
      const inputError = response.status === 422 && url.startsWith('/api/v2/decision-notes')
        ? (await response.json().catch(() => ({}))).detail : null;
      throw new Error(typeof inputError === 'string' && inputError.trim() ? inputError : response.status === 401 ? '로그인이 필요합니다.' :
      response.status === 403 ? '이 매물에 접근할 수 없습니다.' :
      response.status === 404 ? '현재 수집분에서 대상을 찾지 못했습니다.' :
      response.status === 409 ? '자료나 내 조건이 바뀌었습니다. 리포트를 다시 열어 주세요.' :
      response.status === 429 ? '오늘 AI 설명 요청 한도에 도달했습니다. 기본 근거는 계속 볼 수 있습니다.' :
      '자료를 불러오지 못했습니다. 잠시 후 다시 시도해 주세요.');
    }
    return response.json();
  }

  function reason(reason) {
    const value = reason.value == null ? '자료 미확인' : `${esc(reason.value)}${reason.unit === '%/주' ? '%/주' : ''}`;
    const source = reason.inherited ? ` · ${esc(reason.source_region)} 권역 자료` : '';
    const threshold = reason.threshold == null ? '' : ` · 관찰선 ${esc(reason.threshold)}${reason.unit === '%/주' ? '%/주' : ''}`;
    const prior = reason.previous_value == null || String(reason.previous_value) === String(reason.value)
      ? '' : ` · 이전 발행 ${esc(reason.previous_value)}${reason.unit === '%/주' ? '%/주' : ''}`;
    const verdict = reason.role === 'driver' ? (reason.passing ? ' · 조건 충족' : ' · 조건 미충족') : '';
    return `<div class="v2-row"><b>${esc(reason.label)}</b><br>${value}${threshold}${verdict}${source}${prior}</div>`;
  }

  function briefReason(item, includeComparison = false) {
    if (!item) return '';
    const unit = item.unit === '%/주' ? '%/주' : item.unit ? ` ${esc(item.unit)}` : '';
    const value = item.value == null ? '자료 미확인' : `${esc(item.value)}${unit}`;
    const threshold = item.threshold == null ? '' : ` · 기준 ${esc(item.threshold)}${unit}`;
    const prior = !includeComparison || item.previous_value == null || String(item.previous_value) === String(item.value)
      ? '' : ` · 이전 ${esc(item.previous_value)}${unit}`;
    const status = item.role === 'driver' ? (item.passing ? '충족' : '미충족') : '';
    return `<div class="signal-assessment-fact"><b>${esc(item.label)}</b><span>${value}${threshold}${prior}${status ? ` · ${status}` : ''}</span></div>`;
  }

  const driverNames={jeonse_pressure:'전세수급',buyer_interest:'매수심리',sale_momentum:'최근 4주 매매 흐름'};
  const driverMeaning={
    jeonse_pressure:'전세를 찾는 수요에 비해 매물이 빠듯한지 보는 지표입니다. 매매 수요로 옮겨왔다는 뜻은 아닙니다.',
    buyer_interest:'KB 매수우위지수의 앱 관찰선입니다. KB 응답 균형선 100과는 다른 기준입니다.',
    sale_momentum:'이 지역 자체의 최근 4개 주간 매매변동률 평균입니다. 권역 공통 수급 숫자가 같아도 이 값에 따라 등급이 달라집니다.',
  };
  function driverFact(item) {
    const unit=item.unit==='%/주'?'%/주':item.unit?` ${esc(item.unit)}`:'';
    const value=item.value==null?'자료 미확인':`${esc(item.value)}${unit}`;
    const threshold=item.threshold==null?'기준 미확인':`${esc(item.threshold)}${unit} 이상`;
    return `<div class="signal-assessment-fact ${item.passing?'is-met':'is-unmet'}"><b>${item.passing?'✓':'—'} ${esc(driverNames[item.reason_id]||item.label)}</b><span>${value} · ${threshold}</span></div>`;
  }
  function driverDetail(item) {
    const source=item.inherited?`${esc(item.source_region)} 권역 공통 자료`:`${esc(item.source_region)} 지역 자료`;
    return `<div class="v2-row"><b>${item.passing?'충족':'미충족'} · ${esc(driverNames[item.reason_id]||item.label)}</b>
      <p>${esc(driverMeaning[item.reason_id]||'현재 지표와 관찰선을 비교합니다.')}</p>
      <p class="v2-muted">${esc(item.value??'자료 미확인')}${item.unit==='%/주'?'%/주':item.unit?` ${esc(item.unit)}`:''} · 관찰선 ${esc(item.threshold??'미확인')}${item.unit==='%/주'?'%/주':''} · ${source}</p></div>`;
  }

  function listingFieldLinks(item) {
    const query = [item.region, item.name].filter(Boolean).join(' ').trim();
    const auction = item.kind === '경매';
    const search = terms => `https://search.naver.com/search.naver?query=${encodeURIComponent(terms)}`;
    const naverNo = /^[1-9][0-9]{0,11}$/.test(String(item.naver_complex_no || ''))
      ? String(item.naver_complex_no) : null;
    const naver = auction ? `https://map.naver.com/p/search/${encodeURIComponent(query)}` :
      naverNo ? `https://new.land.naver.com/complexes/${naverNo}` :
      search(`${query} 아파트 매매 네이버 부동산`);
    const link = (href, label, note) => `<a class="v2-field-link" href="${esc(href)}" target="_blank" rel="noopener noreferrer" referrerpolicy="no-referrer"><b>${esc(label)} ↗</b><small>${esc(note)}</small></a>`;
    return `<section class="v2-field-check" aria-label="${auction ? '위치와 주변 환경 확인' : '사진 거리뷰 후기 현장 확인'}">
      <h3>${auction ? '위치와 주변 환경 확인' : '사진·거리뷰·후기 확인'}</h3>
      ${item.location_quality === 'complex_point_unverified_entrance' ? '<p class="v2-muted">지도는 단지 대표 위치를 표시해요. 실제 동과 출입구에 따라 거리가 달라질 수 있어요.</p>' : ''}
      <div class="v2-field-grid">
        ${link(naver, auction ? '네이버 지도' : naverNo ? '네이버 부동산' : '네이버 검색', auction ? '위치 참고 · 사건·권리 정보 아님' : naverNo ? '단지 매물·사진' : '단지명으로 매물·사진 찾기')}
        ${!auction && query ? link(`https://map.naver.com/p/search/${encodeURIComponent(query)}`, '네이버 지도', '거리뷰·주변 환경') : ''}
        ${!auction && query ? link(`https://hogangnono.com/search?q=${encodeURIComponent(query)}`, '호갱노노', '단지 검색·거주 후기') : ''}
        ${!auction && query ? link('https://www.asil.kr/asil/index.jsp', '아실', '지도로 이동 · 단지명 검색') : ''}
      </div>
      <p class="v2-muted">${auction ? '지도는 위치 참고용입니다. 법원 공고·사건 서류를 대신하지 않으며 권리·점유 판단에 사용하지 마세요.' : '외부 사이트에서 단지·동·호수가 같은지 확인하세요. 후기와 사진은 분석 점수에 넣지 않습니다.'}</p>
    </section>`;
  }

  function listingPriceSummary(price, failures, stale) {
    if (stale) return '<b>현재 호가를 먼저 확인해 주세요</b><p class="v2-muted">수집 후 시간이 지나 현재 가격과 다를 수 있습니다. 아래 거래 자료는 참고용입니다.</p>';
    const adjusted = listingAdjusted(price);
    if (adjusted) {
      const gap = adjusted.gap_pct;
      const verdict = gap === 0 ? '실거래 기반 추정가와 비슷해요' :
        `실거래 기반 추정가보다 ${Math.abs(gap)}% ${gap < 0 ? '낮아요' : '높아요'}`;
      return `<b>호가가 ${esc(verdict)}</b><p class="v2-muted">전용 ${esc(adjusted.area_m2)}㎡ 실거래 ${esc(adjusted.count)}건에 층 차이와 지역 가격 변화를 반영했어요.</p><p class="v2-muted">거래 기간 ${esc(adjusted.first)} ~ ${esc(adjusted.last)}</p>`;
    }
    const band = listingSparse(price);
    if (band) {
      const ask = price.입력호가;
      const address = band.address_check==='different' ? '매물과 거래 지번이 달라요.' :
        band.address_check==='alias' ? '매물과 거래 단지명이 달라요.' : '매물 지번이 없어요.';
      const match = band.prefix_differs ? '단지명 앞부분이 달라요. 법정동과 네 가지 이상 세부 면적이 맞는 후보예요.' :
        band.rounded_signature ? '같은 법정동과 단지명으로 찾았어요. 전용면적 두 종류 이상이 0.01㎡ 이내로 맞아요.' :
        band.registry_name ? 'K-apt 단지명과 준공연도, 실거래 면적을 대조했어요.' : '법정동·단지명과 두 가지 이상 전용면적을 대조한 후보예요.';
      const position = band.address_check ? address+' 같은 단지인지 먼저 확인하세요.' : !Number.isFinite(ask) || ask <= 0 ? '' :
        ask < band.low ? '호가가 범위 아래에 있어요' : ask > band.high ? '호가가 범위 위에 있어요' : '호가가 범위 안에 있어요';
      return `<b>${money(band.low)} ~ ${money(band.high)}</b>
        <p>${position}</p><p class="v2-muted">${['corroborated','adjacent_size','pooled'].includes(band.support)?'다른 평형 환산 · ':band.similar?'유사 면적 환산 · ':''}전용 ${esc(band.area_m2)}㎡ · 중개거래 ${esc(band.count)}건 · ${esc(band.first)} ~ ${esc(band.last)}</p>
        ${band.address_check?'<p class="v2-muted">'+match+'</p>':''}
        ${band.missing_parcel?'<p class="v2-muted">매물 지번이 없어 법정동·단지명·세부 면적으로 대조했어요. 같은 단지인지 확인해 주세요.</p>':''}`;
    }
    const diff = Number(price?.['호가차이율']);
    if (listingTradeSampleReady(price) && price['호가차이율'] != null && Number.isFinite(diff)) {
      if (price.mixed_area) return `<b>유사 면적 거래 중앙값${diff ? '보다 ' + Math.abs(diff) + '% ' + (diff < 0 ? '낮아요' : '높아요') : '과 같아요'}</b>`;
      if (price.비교개월 > 6) {
        const delta = diff ? `${Math.abs(diff).toLocaleString('ko-KR')}% ${diff < 0 ? '낮아요' : '높아요'}` : '같아요';
        return `<b>${esc(price.비교개월)}개월 거래 중앙값${diff ? '보다' : '과'} ${esc(delta)}</b>`;
      }
      const verdict = diff < 0 ? `비슷한 조건의 최근 거래보다 ${Math.abs(diff).toLocaleString('ko-KR',{maximumFractionDigits:1})}% 낮아요` :
        diff > 0 ? `비슷한 조건의 최근 거래보다 ${diff.toLocaleString('ko-KR',{maximumFractionDigits:1})}% 높아요` : '비슷한 조건의 최근 거래와 비슷해요';
      return `<b>${esc(verdict)}</b>`;
    }
    const ref = listingFloorReference(price);
    if (ref) {
      return `<b>${price.mixed_area?'유사 면적':'같은 면적'} 전체 층은 ${money(ref.최저)} ~ ${money(ref.최고)}</b>
        <p class="v2-muted">최근 6개월 · ${esc(ref.건수)}건 · ${esc(ref.층범위?.[0])}~${esc(ref.층범위?.[1])}층. 비슷한 층의 거래가 부족해 호가 차이는 계산하지 않았어요.</p>`;
    }
    const refreshable = (failures || []).includes('trade_cache_unavailable');
    const checked = price?.evidence_status;
    const identityHeld = ['ambiguous','locality_mismatch','no_exact_trade'].includes(checked);
    const heading = identityHeld ? '같은 단지의 거래인지 확인이 필요해요'
      : refreshable && !checked ? '같은 면적 실거래를 확인하고 있어요' : '가격 비교에 필요한 거래가 부족해요';
    const reason = refreshable && !checked ? '공식 거래 자료를 확인한 뒤 결과를 갱신합니다.'
      : price?.['이유'] || '같은 단지·면적의 최근 거래가 확인되지 않았습니다.';
    return `<b>${esc(heading)}</b><p class="v2-muted">${esc(reason)}</p>
      ${refreshable ? '<button type="button" class="btn" id="v2RefreshTrades">실거래 다시 확인</button><p id="v2RefreshTradesStatus" class="v2-muted" role="status"></p>' : ''}`;
  }

  function listingFloorReference(price) {
    const ref = price?.전체층참고;
    return price?.상태 === '보류' && ref?.건수 >= 3 && ref.최저 > 0 && ref.최고 >= ref.최저 ? ref : null;
  }

  function listingAdjusted(price) {
    const a = price?.adjusted;
    return a && Number.isFinite(a.price) && a.price > 0 && Number.isFinite(a.gap_pct)
      && Number.isInteger(a.count) && a.count >= 3 && a.area_m2 > 0 ? a : null;
  }

  function listingSparse(price) {
    const r = price?.sparse;
    return price?.상태 === '보류' && r && Number.isInteger(r.count) && r.count >= 2 &&
      Number.isFinite(r.low) && r.low > 0 && Number.isFinite(r.high) && r.high > r.low && r.area_m2 > 0 ? r : null;
  }

  function adjustmentDetails(price, item) {
    const r = listingSparse(price);
    if (r && !item.stale && !item.source_conflict) {
      if (r.support==='tower_check'||r.support==='floor_check') {
        const basis = r.support==='tower_check' ? '등기 자료로 확인한 같은 동' : `위아래 ${esc(r.floor_distance)}층 이내`;
        return `<details class="lr-adjustment"><summary>범위는 어떻게 계산했나요?</summary>
          <p>${esc(r.months)}개월 안에 ${basis}에서 거래된 ${esc(r.count)}건을 추렸어요. 면적 차이는 1%와 0.8㎡ 이내예요.</p>
          <p>최근 거래와 가까운 층에 더 큰 비중을 뒀어요. 이 값이 단지 내 같은 면적대의 18개월 보정 중앙값(${esc(r.check_count)}건)과 10% 이내로 맞았어요.</p>
          <p class="v2-muted">KB 지역 변동률(${esc(r.index_date)} 기준)의 75%를 적용했어요. 30층 이하끼리만 층 차이를 보정했어요. 오차를 고려해 위아래 18%로 표시하고 급매·가격 순위에서 제외해요.</p></details>`;
      }
      if (r.support) {
        const peers = r.support==='corroborated', high = r.support==='upper';
        const method = peers
          ? `가까운 면적의 거래는 ${esc(r.anchor_month)} 전용 ${esc(r.anchor_m2)}㎡ 한 건이에요. 같은 단지 ${esc(r.peer_min_m2)}${r.peer_min_m2===r.peer_max_m2?'':'~'+esc(r.peer_max_m2)}㎡ 거래 ${esc(r.count-1)}건을 환산해 대조했어요. 두 값의 차이가 13% 이내라 각각 60%, 40% 반영했어요.`
          : high ? '위아래 7층 이내의 거래만 비교했어요. 30층을 넘으면 층별 할증을 추정하지 않아요.'
          : r.support==='near_floor' ? '위아래 3층 이내에서 면적 차이가 1%와 0.8㎡ 이내인 거래를 골랐어요.'
          : r.support==='pooled' ? '면적 차이 20% 이내 거래가 5건 이상이고 환산 가격이 서로 가까워요.'
          : '면적 차이가 10%와 8㎡ 이내인 거래를 이 집 면적으로 환산했어요.';
        return `<details class="lr-adjustment"><summary>범위는 어떻게 계산했나요?</summary>
          <p>${method}</p>
          <p>${esc(r.months)}개월 안의 전용 ${esc(r.min_m2)}${r.min_m2===r.max_m2?'':'~'+esc(r.max_m2)}㎡ 거래에 ${high?'':'층별 가격 차이의 90%와 '}KB 지역 변동률의 75%를 반영했어요. 기준일은 ${esc(r.index_date)}이에요.</p>
          <p class="v2-muted">${peers?'두 가격을 합친 값':'최근 거래에 더 큰 비중을 둔 평균'}에서 위아래 18%로 넓혀 표시해요. 평면·향은 다를 수 있어요. 급매와 가격 순위에서 제외해요.</p></details>`;
      }
      const source = r.similar
        ? `전용 ${esc(r.min_m2)}${r.min_m2===r.max_m2?'':'~'+esc(r.max_m2)}㎡ 거래를 이 집의 면적으로 환산했어요. 전용면적 차이는 1% 이내, 최대 0.8㎡예요. 평면과 향은 다를 수 있어요.`
        : '전용면적이 0.01㎡ 단위로 같은 거래를 사용했어요.';
      if (r.weighted) {
        const trend = r.trend_pairs && Number.isFinite(r.trend_pp)
          ? `이 단지에서 같은 면적끼리 가격 변화를 비교해 지역 보정폭을 평균 ${r.trend_pp>0?'+':''}${esc(r.trend_pp)}%p 조정했어요. 비교 기간은 ${esc(r.trend_months)}개월이에요.`
          : '단지 흐름에 따른 추가 보정은 적용하지 않았어요.';
        const tower = r.same_tower_count
          ? `이 중 같은 동으로 확인된 ${esc(r.same_tower_count)}건은 가중치를 1.7배로 높였어요.`
          : '같은 동에 별도 가중치를 주지 않았어요.';
        return `<details class="lr-adjustment"><summary>범위는 어떻게 계산했나요?</summary>
          <p>${source} ${esc(r.months)}개월 안의 중개거래 ${esc(r.count)}건 중 최근 거래에 더 큰 비중을 뒀어요. ${tower}</p>
          <p>${esc(price.입력층)}층과의 통상적인 가격 차이는 90%, KB 지역 변동률(${esc(r.index_date)} 기준)은 75% 반영했어요. ${trend}</p>
          ${r.stabilized?'<p>오래된 거래 두 건만 있고 저층과 일반층 차이가 커서, 위 결과와 두 건에 같은 비중을 둔 보정값을 절반씩 반영했어요.</p>':''}
          <p class="v2-muted">${r.stabilized?'최종 보정값':'가중평균'}에서 위아래 ${r.width_pct===18?18:16}%를 잡아 100만원 단위로 넓혔어요. 향·평면은 계약에서 확인되지 않아 가격을 조정하지 않았어요. 급매·가격 순위에서 제외해요.</p></details>`;
      }
      return `<details class="lr-adjustment"><summary>범위는 어떻게 계산했나요?</summary>
        <p>${source} ${r.extended?esc(r.months)+"개월 안에 ":""}서로 다른 달에 거래된 가격을 ${esc(price.입력층)}층 기준으로 맞추고 KB 지역 변동률(${esc(r.index_date)} 기준)${r.extended?'의 80%를':'을'} 반영했어요.</p>
        <p class="v2-muted">보정한 거래의 중앙값에서 위아래 ${r.width_pct===18?18:r.width_pct===16?16:12}%를 잡고 100만원 단위로 넓혀 표시해요. 실제 거래의 최저·최고가는 아니며 급매 판정과 가격 차이 순위에서 제외해요.</p></details>`;
    }
    const a = listingAdjusted(price);
    if (!a || item.stale || item.source_conflict) return '';
    return `<details class="lr-adjustment"><summary>추정가는 어떻게 계산했나요?</summary>
      <dl><div><dt>같은 세부 면적 거래 중앙값</dt><dd>${money(a.raw_median)}</dd></div>
        <div><dt>${esc(price.입력층)}층 기준으로 환산</dt><dd>${money(a.floor_median)}</dd></div>
        <div><dt>${esc(item.region)} 가격 변동 반영</dt><dd>${money(a.index_price ?? a.price)}</dd></div>
        ${a.nearby_count ? `<div><dt>인근 층 실거래 ${esc(a.nearby_count)}건 중앙값</dt><dd>${money(a.nearby_price)}</dd></div>
          <div><dt>최종 추정가</dt><dd>${money(a.price)}</dd></div>` : ''}</dl>
      ${a.nearby_count ? `<p>지역 지수가 내릴 때는 이 단지의 실제 거래에 더 무게를 둬요. 같은 면적의 위아래 2층 거래(${esc(a.nearby_first)} ~ ${esc(a.nearby_last)})에 ⅔, 층·시점 보정값에 ⅓을 반영했어요.</p>` : ''}
      <p class="v2-muted">수도권 층별 가격 차이와 거래월 중순부터 KB 기준일(${esc(a.index_date)})까지의 지역 변동률을 거래별로 반영했어요. 전용면적은 0.01㎡ 단위로 대조하며 평면·향·수리 상태는 반영하지 못해요.</p>
      <p class="v2-muted">추정값은 급매 판정과 가격 차이 순위에서 제외해요.</p></details>`;
  }

  function listingPriceHeading(price) {
    if (listingAdjusted(price)) return '호가가 적정한가요?';
    if (listingSparse(price) && price.sparse.address_check) return '주소 재확인 · 단지 후보의 가격 범위';
    if (listingSparse(price) && ['pooled','adjacent_size','corroborated'].includes(price.sparse.support))
      return '다른 평형을 참고한 가격 범위';
    if (listingSparse(price)) return price.sparse.similar ? '유사 면적으로 추정한 가격 범위' : '거래로 추정한 가격 범위';
    if (listingFloorReference(price)) return '최근 6개월 전체 층 거래 범위';
    if (!listingTradeSampleReady(price)) return '실거래 비교 근거';
    return price.비교개월 > 6 ? '호가와 과거 거래 비교' : '호가, 최근 거래와 비교하면?';
  }

  function listingTradeSampleReady(price) {
    return price?.['상태'] === '관측비교' && Number.isFinite(Number(price['중앙값']))
      && Number(price['중앙값']) > 0 && Number.isFinite(Number(price['표본수'])) && Number(price['표본수']) >= 3;
  }

  // Keep the evidence attached to this specific ad, including a withheld verdict.
  // Re-querying by complex name alone loses the parcel and building match.
  function comparisonPriceNote(item, price) {
    if (item.stale || item.source_conflict ||
        (price.입력호가 != null && Number(price.입력호가) !== Number(item.asking_manwon)) ||
        (price.입력층 != null && Number(price.입력층) !== Number(item.floor)))
      return ['매물 조건 재확인 필요'];
    const period = sample => [sample.first, sample.last].filter(Boolean).join(' ~ ');
    const gap = pct => !Number.isFinite(pct) ? '' : pct === 0 ? '호가와 비슷' :
      '호가가 ' + Math.abs(pct) + '% ' + (pct < 0 ? '낮음' : '높음');
    const note = (...parts) => parts.filter(Boolean);
    const a = listingAdjusted(price);
    if (a) return note('실거래 기반 추정가 ' + money(a.price), gap(a.gap_pct), a.count + '건', period(a));
    const band = listingSparse(price);
    if (band) {
      if (band.address_check || band.missing_parcel) return ['같은 단지인지 주소 확인 필요'];
      return note(listingPriceHeading(price), money(band.low) + ' ~ ' + money(band.high),
        band.count + '건', period(band));
    }
    if (listingTradeSampleReady(price)) {
      const basis = price.mixed_area ? '유사 면적' : price.비교개월 > 6 ? price.비교개월 + '개월' : '최근 거래';
      return note(basis + ' 중앙값 ' + money(price.중앙값), gap(price.호가차이율),
        price.표본수 + '건', price.거래월범위 || price.비교기준일);
    }
    const ref = listingFloorReference(price);
    if (ref) return note(price.mixed_area ? '유사 면적 전체 층' : '전체 층',
      money(ref.최저) + ' ~ ' + money(ref.최고), ref.건수 + '건', '비슷한 층 거래 부족');
    return [price.이유 || '같은 조건의 거래 부족'];
  }

  // A price comparison is useful only when the same-condition sample is usable.
  // Keep missing, stale and conflicting prices out of the visual comparison too.
  function listingPriceChart(item, price) {
    const a = listingAdjusted(price);
    const asking = Number(item.asking_manwon), median = a?.price ?? Number(price['중앙값']);
    if (item.stale || item.source_conflict || (!a && !listingTradeSampleReady(price))
        || !Number.isFinite(asking) || asking <= 0) return '';
    const max = Math.max(asking, median);
    const bar = (label, value, kind) => `<div class="lr-price-row"><div><span>${label}</span><b>${money(value)}</b></div>
      <div class="lr-bar-track" aria-hidden="true"><span class="${kind}" style="width:${value / max * 100}%"></span></div></div>`;
    return `<div class="lr-price-chart" aria-label="${a?'호가와 실거래 기반 추정가 비교':price.mixed_area?'호가와 유사 면적 실거래 중앙값 비교':'호가와 동일 조건 실거래 중앙값 비교'}">
      ${bar('이 매물 호가', asking, 'lr-bar-asking')}${bar(a?'실거래 기반 추정가':'실거래 중앙값', median, 'lr-bar-trade')}
      ${a ? '' : '<p class="v2-muted">중앙값은 비교 거래를 가격순으로 놓았을 때 가운데 값입니다. 적정 매수가를 뜻하지 않습니다.</p>'}</div>`;
  }

  function listingHighlights(report) {
    const group = (title, rows, kind) => rows?.length ? `<div class="lr-highlight ${kind}"><h4>${title}</h4>
      <ul>${rows.map(row => `<li>${esc(row.text)}</li>`).join('')}</ul></div>` : '';
    const extra = rows => (rows || []).filter(row => row.evidence !== 'trades');
    const content = group('확인된 근거', extra(report.positive), 'lr-positive') + group('함께 볼 주의점', extra(report.cautions), 'lr-caution');
    return content ? `<section class="lr-highlights" aria-label="매물의 근거와 주의점">${content}</section>` : '';
  }

  function priceBandFacts(item, price) {
    const band = price?.['가격대'];
    if (!listingTradeSampleReady(price) || item.stale || item.source_conflict) return '';
    if (price.mixed_area) return '<p class="v2-muted">인근 층 거래에는 0.1㎡로 반올림할 때만 면적이 같은 집이 포함될 수 있어요. 급매 판정에서는 제외해요.</p>';
    if (price.비교개월 > 6) return '<p class="v2-muted">최근 6개월 거래가 3건 미만이라 기간을 넓혔어요. 급매 판정과 가격 차이 순위에서 제외해요.</p>';
    if (!band) {
      const why = price['입력층'] == null ? '층을 확인하지 못해 전체 층과 비교했어요.'
        : price['표본수'] < 5 ? '거래가 5건 미만이라 가격대 해석에 주의하세요.'
        : '단지명·준공연도 일치와 최근 여러 달의 거래가 더 필요해요.';
      return `<p class="v2-muted">비교 근거 제한 · ${why}</p>`;
    }
    const screen = item.price_screen;
    const reasons = screen?.candidate && !item.refresh_failed && !item.refresh_due && !item.degraded
      ? (screen.reasons || []).map(esc).join(' · ') : '';
    return `<div class="lr-band">
      <span>${esc(band['준공연도'])}년 준공 · ${esc(price['입력층'])}층 기준 위아래 2층 · ${esc(band['거래월수'])}개월에 걸친 거래</span>
      <b>가운데 50% 가격대 · ${money(band['하단'])} ~ ${money(band['상단'])}</b>
      ${reasons ? `<p><strong>가격차 후보</strong> · 실거래 하위 25% 경계보다 낮고 중앙값보다 5% 이상 낮아요. ${reasons}. 매도 사유와 수리비를 확인하세요.</p>` : ''}
    </div>`;
  }

  function listingTradeFacts(price) {
    if (!listingTradeSampleReady(price)) {
      return `<p class="v2-muted">${esc(price?.['이유'] || '같은 단지·전용면적의 최근 거래 근거가 부족합니다.')}</p>`;
    }
    const range = Array.isArray(price['범위']) && price['범위'].length === 2
      && price['범위'].every(value => Number.isFinite(Number(value)) && Number(value) > 0)
      ? `${money(price['범위'][0])} ~ ${money(price['범위'][1])}` : '범위 미확인';
    return `<div class="v2-fact-grid">
      <div><small>비교 거래</small><b>${esc(price['표본수'])}건</b></div>
      <div><small>중앙값</small><b>${money(price['중앙값'])}</b></div>
      <div><small>관측 범위</small><b>${esc(range)}</b></div>
    </div><p class="v2-muted lr-comparison-basis">${price.match_method==='parcel_area_apt_seq'?'공유 지번·단지명·세부 면적 대조 · ':price.match_method==='building_apt_seq'?'지번·건물 동·국토부 단지번호 대조 · ':price.match_method==='parcel_apt_seq'?'주소·국토부 단지번호 대조 · ':''}${esc(price['비교기준'] || '같은 단지·전용면적의 최근 신고 거래')} · ${esc(price['거래월범위'] || price['비교기준일'] || '기준일 미확인')}</p>
    <p class="v2-muted">층·집 상태·거래 시점에 따라 달라집니다. 가격 차이를 할인율로 해석하지 마세요.</p>`;
  }

  function listingComplexContext(complex, item) {
    const signal = complex?.['단지시그널'];
    if (complex?.identity_status !== 'single_observed' || !signal)
      return '<p class="v2-muted">확인된 단지 거래 근거가 부족해 단지 참고 신호를 표시하지 않습니다.</p>';
    const regional = listingRegionSignal(item);
    if (regional?.previous && signal['등급'] === 'HELD'
        && signal['근거부족']?.length === 1 && signal['근거부족'][0] === '지역 안전 판정')
      return `<div class="v2-row"><b>단지 등급 · 새 지역 신호 대기 중</b>
        <p class="v2-muted">위의 직전 등급은 지역 전체의 흐름입니다. 단지 등급은 새 지역 신호와 단지 거래를 함께 확인한 뒤 계산합니다.</p></div>`;
    const grade = signal['판정상태'] === 'held' || signal['등급'] === 'HELD'
      ? '판단 보류' : historicalGradeLabel(signal['등급']);
    const regionGrade = complex['시그널'] === 'HELD' ? '판단 보류'
      : historicalGradeLabel(complex['시그널']);
    return `<div class="v2-row"><b>단지 참고 신호 · ${esc(grade)}</b>
      ${!regional && complex['시그널'] ? `<p class="v2-muted">지역 신호 ${esc(regionGrade)}와 별개로, 단지 거래·전세·가격 자료를 합친 참고 지표입니다.</p>` : ''}
      ${signal['주의'] ? `<p class="v2-muted">${esc(signal['주의'])}</p>` : ''}
      <p class="v2-muted">이 매물의 가격 적정성이나 매수 권고가 아닙니다. 매물별 실거래 비교는 위 근거를 따릅니다.</p></div>`;
  }

  function askingHistory(item) {
    const points = item.asking_history;
    if (!Array.isArray(points) || !points.length || points.length > 6
        || points[0]?.asking_manwon !== Number(item.asking_manwon)
        || points.some((p,i) => !Number.isSafeInteger(p?.asking_manwon) || p.asking_manwon <= 0
          || !/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\+09:00$/.test(p.observed_at)
          || !Number.isFinite(Date.parse(p.observed_at))
          || (i && points[i-1].observed_at <= p.observed_at))) return '';
    const rows = points.map((p,i) => {
      const prior = points[i+1]?.asking_manwon;
      const diff = prior ? p.asking_manwon - prior : 0;
      const date = p.observed_at.slice(0,10);
      const sameDay = points.some(q => q !== p && q.observed_at.startsWith(date));
      const when = date.slice(5).replace('-', '.') + (sameDay ? ' '+p.observed_at.slice(11,16) : '');
      const change = diff ? money(Math.abs(diff)) + (diff < 0 ? ' 인하' : ' 인상') : '기준 호가';
      return `<tr><th scope="row"><time datetime="${esc(p.observed_at)}" title="${esc(date)}">${esc(when)}</time></th>
        <td>${money(p.asking_manwon)}</td><td>${change}</td></tr>`;
    }).join('');
    return `<table class="lr-asking-history"><caption>같은 원천 매물의 수집 호가 변화 · 최근 90일</caption>
      <thead><tr><th scope="col">관측일</th><th scope="col">호가</th><th scope="col">직전 대비</th></tr></thead>
      <tbody>${rows}</tbody></table><p class="v2-muted">${points.length === 1
        ? '비교할 이전 호가가 아직 없습니다.'
        : '호가가 달라진 것을 확인한 날입니다. 실제 변경일이나 거래일과 다를 수 있습니다.'}</p>`;
  }

  function listingSourcePriceFacts(item) {
    if (item.stale || item.source_conflict) return '<p class="v2-muted">원천 호가가 오래됐거나 서로 충돌해 다른 호가와의 비교도 보류합니다.</p>';
    const asking = item.asking_comparison || {};
    const reduction = item.price_reduction || {};
    const sample = asking['상태'] === '관측비교' && Number(asking['표본수']) >= 3
      && Number.isFinite(Number(asking['중앙값'])) && Number(asking['중앙값']) > 0
      && Number.isFinite(Number(asking['호가차이율']))
      ? `<div class="v2-row"><b>같은 공급사의 현재 수집 호가 ${esc(asking['표본수'])}건</b>
          <p class="v2-muted">같은 단지·전용면적의 다른 매물 중앙값 ${money(asking['중앙값'])}.
          이 매물 호가와의 차이 ${esc(asking['호가차이율'])}%는 실거래 할인율이 아니며 층·동·상태가 다를 수 있습니다.</p></div>` : '';
    const drop = reduction['상태'] === '수집호가인하관측' && Number.isFinite(Number(reduction['차이율']))
      && Number(reduction['차이율']) < 0
      ? `<div class="v2-row"><b>같은 원천 매물의 수집 호가 변화</b>
          <p class="v2-muted">이전 관측보다 ${esc(Math.abs(Number(reduction['차이율'])))}% 낮게 수집됐습니다.
          실제 거래가·현재 판매 여부·인하 이유는 확인되지 않았습니다.</p></div>` : '';
    const peers = asking.layout_peers;
    const layout = sample && Number.isInteger(peers?.표본수) && peers.표본수 >= 3
      && Number.isFinite(peers.중앙값) && peers.중앙값 > 0 && Number.isFinite(peers.호가차이율)
      && item.direction && item.rooms && item.supply_m2
      ? `<div class="v2-row"><b>${esc(item.direction)}향 · 방 ${esc(item.rooms)}개 · 공급 ${esc(item.supply_m2)}㎡</b>
          <p>같은 단지에서 전용면적과 이 조건이 같은 다른 광고 ${esc(peers.표본수)}건의 호가 중앙값은 ${money(peers.중앙값)}예요. 이 집은 ${peers.호가차이율===0?'비슷해요':esc(Math.abs(peers.호가차이율))+'% '+(peers.호가차이율>0?'높아요':'낮아요')}.</p>
          <p class="v2-muted">실제 평면과 동·층은 다를 수 있어요. 같은 집의 광고가 여럿일 수도 있어요.</p></div>` : '';
    const history = askingHistory(item);
    return history || sample || drop ? (history || drop) + (layout || sample)
      : '<p class="v2-muted">비교할 다른 매물 호가나 같은 매물의 가격 변화 관측이 아직 부족합니다.</p>';
  }

  function listingBudgetSummary(fit, failures, canCompare) {
    if ((failures || []).includes('buyer_profile_unavailable'))
      return '<b>내 예산 정보를 지금 불러오지 못했어요</b><p class="v2-muted">잠시 후 다시 열어 주세요. 가격 비교는 위에서 따로 확인할 수 있어요.</p>';
    const gap = Number(fit?.gap_manwon);
    if (fit?.status === 'within' && fit.gap_manwon != null && Number.isFinite(gap) && gap >= 0)
      return `<b>내 매수 예산 안에 들어와요</b><p class="lr-budget-gap">상한까지 <strong>${esc(gapMoney(gap))}</strong> 남습니다.</p><p class="v2-muted">저장한 매수력과 호가의 차이입니다. 세금·수리비와 대출 승인은 별도 확인하세요.</p>`;
    if (fit?.status === 'above' && fit.gap_manwon != null && Number.isFinite(gap) && gap < 0)
      return `<b>내 매수 예산을 넘어가요</b><p class="lr-budget-gap">상한보다 <strong>${esc(gapMoney(Math.abs(gap)))}</strong> 높습니다.</p><p class="v2-muted">세금·수리비를 포함해 자금 계획을 다시 확인하세요.</p>`;
    if (fit?.reason_code === 'region_mismatch' && canCompare)
      return '<b>이 지역 기준으로 자금을 확인하세요</b><p class="v2-muted">저장한 예산 상한을 이 지역에 그대로 적용할 수 없어요. ‘이 호가로 자금 비교’를 누르면 매물 소재지 기준으로 필요한 현금과 월 상환액을 계산해요.</p>';
    const needsProfile=!fit?.reason_code||['unconfirmed_power','power_changed'].includes(fit.reason_code);
    return `<b>${needsProfile?'내 자금을 입력하고 비교해 보세요':'예산 비교를 보류합니다'}</b><p class="v2-muted">${esc(fit?.reason || '현금과 대출 조건을 확정하면 이 호가가 예산 안에 드는지 비교합니다.')}</p>${needsProfile?'<button type="button" class="btn" id="v2BudgetSetup">내 자금 확인</button>':''}`;
  }

  function listingFinance(report){
    const finance=report.finance, item=report.subject;
    if(!finance || !['within','above'].includes(report.buyer_fit?.status) ||
       item.stale || item.source_conflict || item.region_identity_status!=='matched' ||
       !item.exclusive_m2 || !['일반매물','급매','찐매물'].includes(item.kind) ||
       ![finance.cash,finance.monthly,finance.monthly_plus_one,finance.rate,finance.years]
         .every(v=>Number.isFinite(v)&&v>=0))return '';
    const fmt=formatManwon;
    const limit=monthlyLimitText(finance.monthly_limit);
    const caution=finance.needs_income?'소득 확인 필요 · ':finance.shortfall>0?'현금 '+fmt(finance.shortfall)+' 부족 · ':'';
    return '<section class="lr-finance" aria-label="저장한 자금 기준 추정">'+
      '<div>필요 현금 <strong>'+fmt(finance.cash)+'</strong></div>'+
      '<div>월 상환액 <strong>'+fmt(finance.monthly)+'</strong></div>'+
      '<p>'+caution+'연 '+(finance.rate*100).toFixed(2)+'% · '+finance.years+
      '년 · 금리 1%p 상승 시 월 '+fmt(finance.monthly_plus_one)+'</p>'+
      (limit?'<p class="loan-limit">'+esc(limit)+'</p>':'')+
      '<p>'+(Number.isFinite(finance.loan)?'신규 대출 '+fmt(finance.loan)+' 가정. ':'')+
      '기존 대출 상환액은 고정했습니다. 필요 현금은 취득·이사·수리 비용을 포함합니다. 세율과 대출 가능 여부는 별도 확인하세요.</p></section>';
  }

  function showReportDrawer(origin) {
    document.getElementById('_toast')?.remove();
    const legacyPanel = document.getElementById('advPanel');
    if (legacyPanel?.style.display === 'flex') {
      if (typeof window.clearListingReportContext === 'function') window.clearListingReportContext();
      legacyPanel.style.display = 'none';
    }
    const dialog = document.getElementById('v2ReportDlg');
    resetReportMap();
    document.getElementById('v2ReportBody').onscroll = null;
    if (!dialog.open) {
      const active = origin?.isConnected ? origin : document.activeElement;
      reportReturnFocus = !discoveryReturn && active !== document.body ? active : null;
      dialog.show();
    } else if (!discoveryReturn && origin?.isConnected && !dialog.contains(origin)) reportReturnFocus = origin;
    return dialog;
  }

  let mapSubject = null;
  const compactMap = window.matchMedia('(max-width:700px)');
  function resetReportMap() {
    mapSubject = null;
    window.clearReportPin?.();
    window.clearV2StationRoute?.();
    document.body.classList.remove('v2-report-map');
    setMapExpanded(false);
  }

  function setMapExpanded(expanded) {
    document.getElementById('v2ReportDlg').classList.toggle('v2-map-expanded', expanded);
    const toggle = document.getElementById('v2MapSpace');
    toggle.setAttribute('aria-pressed', String(expanded));
    toggle.textContent = expanded ? '리포트 크게' : '지도 크게';
  }

  function revealCurrentListingMap(item) {
    let tab = document.body.className.match(/(?:^|\s)tab-(all|general|quicksale|auction)(?:\s|$)/)?.[1];
    if (!tab && item && typeof window.switchTab === 'function') {
      tab = {일반매물:'general',급매:'quicksale',찐매물:'quicksale',경매:'auction'}[item.kind] || 'all';
      window.switchTab(tab);
    }
    mapSubject = item;
    if (!compactMap.matches) return true;
    const mapId = {all:'laMap',general:'hbMap',quicksale:'qsMap',auction:'auctionMap'}[tab];
    const map = mapId && document.getElementById(mapId);
    // The list view hides the map. Reveal it before measuring the Leaflet container.
    document.body.classList.add('v2-report-map');
    try {
      if (map?.getClientRects().length && window.focusV2ReportMap?.(mapId, item)) return true;
    } catch (_) { /* The report remains usable if the map fails. */ }
    document.body.classList.remove('v2-report-map');
    setMapExpanded(false);
    return false;
  }

  function explanationHtml(result, report) {
    const labels = new Map(report.type === 'region'
      ? (report.assessment?.reasons || []).map(item => [item.reason_id, item.label || item.reason_id])
      : report.type === 'listing'
        ? (report.evidence || []).map(item => [item.id, item.label || item.id])
        : (report.items || []).map((item, index) => [`item_${index}`, item.listing?.name || '비교 매물']));
    return `<div class="v2-row"><b>${result.source === 'model_validated' ? '근거를 쉽게 풀어봤어요' : '기본 근거 설명'}</b>
      ${result.source === 'model_validated' ? '' : '<p class="v2-muted">검증된 추가 설명 대신 현재 리포트의 근거만 정리했습니다.</p>'}
      <p>${esc(result.summary || '')}</p>
      ${(result.claims || []).map(claim => `<p>${esc(claim.text)} <small class="v2-muted">근거: ${claim.evidence_ids.map(id => esc(labels.get(id) || id)).join(' · ')}</small></p>`).join('')}
      ${(result.cautions || []).map(item => `<p class="v2-caution">확인: ${esc(item)}</p>`).join('')}
      <p class="v2-muted">${esc(result.limit || '')}</p></div>`;
  }

  async function askExplanation(report, payload, target, isCurrent) {
    if (!target || !isCurrent()) return;
    if (!enabled('contextual_explanations_enabled')) {
      target.textContent = '추가 AI 설명은 잠시 중지됐습니다. 기본 근거 리포트는 계속 볼 수 있습니다.';
      return;
    }
    target.textContent = '선택한 리포트의 근거를 확인해 설명을 준비하고 있습니다…';
    const options = {method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify({...payload, mode:payload.mode || 'easy'})};
    try {
      let job = await json(`/api/v2/reports/${encodeURIComponent(report.report_id)}/explanations`, options);
      for (const delay of [2000,5000,10000,10000,10000,10000]) {
        if (!isCurrent()) return;
        if (document.hidden) {
          target.textContent = '화면을 다시 볼 때 설명 버튼을 누르면 작업 결과를 이어서 확인합니다.';
          return;
        }
        if (job.status === 'succeeded' || job.status === 'failed') break;
        await new Promise(resolve => setTimeout(resolve, delay));
        if (!isCurrent()) return;
        if (document.hidden) {
          target.textContent = '화면을 다시 볼 때 설명 버튼을 누르면 작업 결과를 이어서 확인합니다.';
          return;
        }
        job = await json(`/api/v2/report-jobs/${encodeURIComponent(job.job_id)}`);
      }
      if (!isCurrent()) return;
      target.innerHTML = job.result ? explanationHtml(job.result, report) :
        '<p class="v2-muted">설명을 계속 준비 중입니다. 잠시 뒤 다시 눌러 상태를 확인해 주세요. 기본 리포트는 그대로 사용할 수 있습니다.</p>';
    } catch (error) {
      if (isCurrent()) target.textContent = `${error.message} 기본 근거 리포트는 계속 볼 수 있습니다.`;
    }
  }

  function issuedHistoryHtml(result) {
    if (result.status === 'identity_unverified')
      return '<p>지역 코드의 출처를 확인할 수 없어 과거 발행 기록을 연결하지 않았습니다.</p>';
    if (!result.records?.length)
      return '<p>저장된 발행 기록이 없습니다. 과거 판정을 재계산해 채우지 않습니다.</p>';
    const changeText = {method_change:'계산 기준 변경',source_revision:'같은 관측일의 원천 수정',
      safety_change:'같은 관측일의 자료 안전 상태 변경',backfilled_observation:'이전 관측일을 뒤늦게 발행',
      grade_change:'판정 또는 안전 상태 변경',new_observation:'새 관측일',
      first_record:'표시 범위의 이전 기록 없음'};
    return `<p class="v2-muted">최근 ${result.records.length}건의 실제 발행 기록입니다. 과거 판정은 현재 신호나 미래 가격 예측이 아닙니다.</p>
      <ol class="signal-issued-list">${result.records.map(item=>{
        const conditions=(item.drivers||[]).map(d=>`${esc(d.label||'조건')} ${d.passing?'충족':'미충족'}`).join(' · ');
        const cautions=(item.cautions||[]).map(esc).join(' · ');
        return `<li><div class="signal-issued-head"><b>${esc(item.grade||'판단 보류')}</b><span>${esc(Object.hasOwn(changeText,item.change)?changeText[item.change]:'발행 기록')}</span></div>
          <p>발행 ${esc(String(item.issued_at||'').replace('T',' ').slice(0,16))} KST · KB ${esc(item.asof||'기준일 미확인')}</p>
          ${conditions?`<p>${conditions}</p>`:''}${cautions?`<p>반대·주의 근거: ${cautions}</p>`:''}
          ${item.status==='held'?'<p class="v2-caution">발행 당시에도 판단을 보류했습니다.</p>':''}</li>`;
      }).join('')}</ol>`;
  }

  async function paintRegion(region, regionId) {
    const generation = ++regionGeneration;
    const target = document.getElementById('haesolPanel');
    if (!target) return;
    const summary = document.getElementById('signalSummary');
    summary?.replaceChildren();
    target.classList.remove('after-chart');
    target.dataset.reportRegion = region;
    if (!enabled('report_v2_enabled')) {
      target.innerHTML = '<p class="v2-row v2-caution">독립 근거 리포트가 일시 중지됐습니다. 위 지역 배지와 출처 기준일만 참고하고, 재개 후 근거·반대 근거를 확인해 주세요.</p>';
      return;
    }
    try {
      const ref=regionId && regionId.startsWith('kb:') ? regionId : region;
      const report = await json(`/api/v2/regions/${encodeURIComponent(ref)}/report`);
      if (generation !== regionGeneration || target.dataset.reportRegion !== region) return;
      const a = report.assessment;
      const changed = a.change?.type;
      const changedLabels = (a.change?.changed_reasons || []).map(id =>
        id === 'grade' ? '등급' : id === 'safety_status' ? '자료 안전 상태' :
          a.reasons.find(r => r.reason_id === id)?.label || '확인되지 않은 변경 항목');
      const change = changed === 'first_observation' ? '비교할 이전 발행 기록이 없습니다.' :
        changed === 'method_change' || changed === 'mixed_change'
          ? '계산 기준이 달라져 지난 판정과 단순 비교할 수 없습니다.' :
        changed === 'freshness_change' ? '시장 지표는 같지만 원천 갱신이 지연돼 현재 판정을 보류합니다.' :
        changed === 'explanation_change' ? '같은 기준일의 판정은 유지되며 매도주의 보정 근거 설명이 추가됐습니다.' :
        changed === 'market_change' || changed === 'source_revision'
          ? `이전 ${esc(a.change.previous_grade || '판정')}에서 ${changedLabels.map(esc).join(' · ')} 근거가 달라졌습니다.${changed === 'source_revision' ? ' 같은 기준일의 원천 수정입니다.' : ''}` :
          '이전 발행 판정에서 확인된 근거 변화가 없습니다.';
      const cautionLead = report.cautions?.find(item=>item.role!=='driver') || report.cautions?.[0];
      const previous = previousSignal({...a,last_published:report.last_published},report.asof);
      const held = a.assessment_status === 'held' && !previous;
      const heldReasons = report.unknowns.length
        ? report.unknowns.slice(0,2).map(riskLabel).join(' · ') +
          (report.unknowns.length > 2 ? ` · 그 밖의 사유 ${report.unknowns.length - 2}건` : '')
        : '자료와 지역 기준을 확인하기 전까지 판정을 보류합니다.';
      const drivers=(a.reasons||[]).filter(item=>item.role==='driver');
      const rule=a.buy_rule||{};
      const met=Number(rule.passed);
      const gradedBuy=!held&&['BUY','STRONG_BUY'].includes(a.raw_grade)&&drivers.length===3
        &&Number(rule.total)===3&&rule.expected_grade===a.raw_grade;
      const ruleText=['BUY','STRONG_BUY'].includes(a.raw_grade)
        &&Number(rule.total)===3&&Number(rule.strong_buy_min)===3&&Number(rule.buy_min)===2
        ? '세 조건 중 3개를 충족하면 강력매수, 2개를 충족하면 매수로 계산합니다. 자료 안전성 검증을 통과해야 현재 판정으로 표시합니다.' : '';
      const supply=drivers.find(item=>item.reason_id==='jeonse_pressure');
      const priceDriver=drivers.find(item=>item.reason_id==='sale_momentum');
      const commonMet=drivers.filter(item=>item.reason_id!=='sale_momentum').every(item=>item.passing);
      const watch=(previous?previous.grade==='WATCH':!held&&a.raw_grade==='WATCH')?(previous||a).watch_detail:null;
      const watchTitle=watch && watchLabel(watch.code)?gradeText('WATCH',watch.code):'';
      const why=watchTitle?watch.reason:gradedBuy
        ? supply?.inherited&&supply.source_region&&commonMet&&priceDriver
          ? `${supply.source_region} 공통 지표인 전세수급과 매수심리는 기준을 충족했어요. ${region} 자체의 최근 4주 매매 흐름은 상승 기준에 ${priceDriver.passing?'도달했어요.':'못 미쳤어요.'}`
          : `전세수급·매수심리·최근 4주 매매 흐름 중 ${met}개가 앱의 강세 관찰선을 넘었습니다.`
        : '';
      const limits=(report.cautions||[]).filter(item=>item.role!=='driver');
      const lead=watchTitle?(previous?'직전 신호 · ':'')+watchTitle:
        previous?'직전 신호 · '+historicalGradeLabel(previous.grade):
        gradedBuy?a.display_grade:a.summary;
      target.innerHTML = `<section class="signal-assessment" aria-label="지역 시그널 요약과 근거">
        <div class="signal-assessment-heading">
          <div><p class="v2-report-lead">${esc(lead)}${gradedBuy?' · 세 조건 중 '+met+'개 충족':''}</p>
            ${why?`<p class="signal-assessment-why">${esc(why)}</p>`:''}</div>
          ${document.getElementById('sigsub')?.textContent.includes('KB '+report.asof+' 기준')?'':'<p class="v2-muted">판정 기준일 '+esc(report.asof)+'</p>'}
        </div>
        <div class="signal-assessment-highlights">
          <section class="signal-assessment-highlight"><h3>${held ? '판단 보류 이유' : '판정에 쓴 세 조건'}</h3>
            ${held ? `<p>${esc(heldReasons)}</p>` : drivers.length ? drivers.map(driverFact).join('') : '<p>조건 자료를 확인할 수 없습니다.</p>'}
          </section>
          <section class="signal-assessment-highlight signal-assessment-caution"><h3>${held ? '추가로 확인할 지표' : '함께 확인할 점'}</h3>
            ${cautionLead ? briefReason(cautionLead, true) : '<p>연결된 지표에서 별도 반대 근거를 찾지 못했습니다. 위험이 없다는 뜻은 아닙니다.</p>'}
          </section>
        </div>
        <details class="signal-evidence-details"><summary>세 조건의 뜻과 판단 한계</summary>
          <h3>${held ? '기본 규칙의 세 조건 · 현재 판정 아님' : '세 조건을 어떻게 읽나요?'}</h3>${ruleText?`<p>${ruleText}</p>`:''}${drivers.length ? drivers.map(driverDetail).join('') :
            '<p>조건 자료를 확인할 수 없습니다.</p>'}
          <h3>같이 볼 위험과 한계</h3>${limits.length ? limits.map(reason).join('') :
            '<p>현재 연결된 지표에서 별도 반대 근거를 확인하지 못했습니다. 위험이 없다는 뜻은 아닙니다.</p>'}
          ${!previous && report.unknowns.length ? `<p class="v2-row v2-caution">판단 보류 이유: ${report.unknowns.map(x => esc(riskLabel(x))).join(' · ')}</p>` : ''}
          <p class="v2-muted">${previous?'KB '+esc(previous.asof)+' 기준으로 발행된 신호입니다. 새 발표 전까지 등급 변화를 집계하지 않습니다.':esc(change)}</p>
          ${held ? `<details><summary>기존 규칙 산출값</summary><p>${esc(historicalGradeLabel(a.raw_grade))} · 검증되지 않아 현재 판정으로 쓰지 않습니다.</p></details>` : ''}
          <p class="v2-muted">${esc(a.scope_note)} 매수우위지수 100은 KB의 응답 균형선이고, 앱의 강세 관찰선은 별도 기준입니다. 지역 신호는 개별 매물 가격·수익을 보장하지 않습니다.</p>
          ${!previous && enabled('contextual_explanations_enabled') ? `<div class="v2-row"><b>더 쉽게 이해하기</b><p class="v2-muted">요청할 때만 AI 설명을 만듭니다. 판정과 숫자는 위 리포트 그대로이며 비용 제한·오류 시 기본 설명을 보여 줍니다.</p>
            <button type="button" class="btn" id="v2RegionExplain">쉽게 설명</button>
            <button type="button" class="btn" id="v2RegionCounter">반대 근거 보기</button>
            <div id="v2RegionExplanation" role="status" aria-live="polite"></div></div>` : ''}
          <button type="button" class="btn" id="v2RegionDiscover">이 지역 매물 비교</button>
          <button type="button" class="btn" id="v2RegionNote">관심 이유 기록</button>
          <details><summary>이 판정 보관하기</summary><p class="v2-muted">저장 당시 근거로 남습니다. 현재 판정은 위에서 다시 확인하세요.</p>
            <button type="button" class="btn" id="v2RegionSave">${previous?'직전 판정 저장':'현재 판정 저장'}</button>
            <button type="button" class="btn" id="v2RegionSaved">저장본 보기</button>
            <p id="v2RegionSaveStatus" class="v2-muted" role="status"></p></details>
        </details>
        <details class="signal-issued-details" id="v2IssuedHistory"><summary>과거 발행 기록 보기</summary>
          <div id="v2IssuedHistoryBody"></div></details>
      </section>`;
      if (!held && summary) {
        summary.append(target.querySelector('.signal-assessment-heading'));
        target.classList.add('after-chart');
      }
      const history = target.querySelector('#v2IssuedHistory');
      history.addEventListener('toggle', async () => {
        if (!history.open || history.dataset.loaded === 'true' || history.dataset.loading === 'true') return;
        const body = target.querySelector('#v2IssuedHistoryBody');
        history.dataset.loading = 'true';
        body.innerHTML = '<p role="status">발행 기록을 불러오고 있습니다…</p>';
        try {
          const result = await json(`/api/v2/regions/${encodeURIComponent(ref)}/issued-history`);
          if (generation !== regionGeneration || target.dataset.reportRegion !== region) return;
          body.innerHTML = issuedHistoryHtml(result);
          history.dataset.loaded = 'true';
        } catch (_) {
          if (generation === regionGeneration && target.dataset.reportRegion === region)
            body.textContent = '발행 기록을 불러오지 못했습니다. 닫았다가 다시 열어 주세요.';
        } finally {
          history.dataset.loading = 'false';
        }
      });
      target.querySelector('#v2RegionDiscover').onclick = () => openDiscovery(region);
      for (const [id, mode] of [['v2RegionExplain','easy'],['v2RegionCounter','counterevidence']]) {
        const button = target.querySelector(`#${id}`);
        if (button) button.onclick = () => askExplanation(report,
          {type:'region',key:ref,mode}, target.querySelector('#v2RegionExplanation'),
          () => generation === regionGeneration && target.dataset.reportRegion === region);
      }
      target.querySelector('#v2RegionNote').onclick = () => openNote('region', region, report.report_id);
      target.querySelector('#v2RegionSaved').onclick = () => openSavedReports(report.subject.region_id);
      target.querySelector('#v2RegionSave').onclick = async event => {
        const button = event.currentTarget, status = target.querySelector('#v2RegionSaveStatus');
        button.disabled = true;
        status.textContent = '판정을 저장하고 있습니다…';
        try {
          await json('/api/v2/report-snapshots', {method:'POST',
            headers:{'Content-Type':'application/json'},
            body:JSON.stringify({type:'region',region:ref,report_id:report.report_id})});
          if (generation === regionGeneration && target.dataset.reportRegion === region)
            status.textContent = '이 시점의 지역 판정을 저장했습니다.';
        } catch (error) {
          if (generation === regionGeneration && target.dataset.reportRegion === region)
            status.textContent = error.message;
        } finally {
          if (generation === regionGeneration) button.disabled = false;
        }
      };
    } catch (_) {
      if (generation === regionGeneration && target.dataset.reportRegion === region) {
        target.innerHTML = '<div class="v2-row v2-caution" role="alert"><b>판정 근거를 확인할 수 없습니다</b>' +
          '<p>지금 보이는 등급만으로 매수 판단하지 마세요. 근거를 다시 불러와 확인해 주세요.</p>' +
          '<button type="button" class="btn" id="v2RegionRetry">근거 다시 확인</button></div>';
        target.querySelector('#v2RegionRetry').onclick = () => paintRegion(region, regionId);
      }
    }
  }

  async function openListing(key, fromDiscovery = false, origin = null) {
    if (!key) return;
    window.clearV2StationRoute?.();
    discoveryReturn = fromDiscovery ? {tab:location.hash.slice(1), key} : null;
    document.getElementById('v2BackToDiscovery').hidden = !discoveryReturn;
    if (!enabled('report_v2_enabled')) {
      if (typeof window.openListingReport === 'function') window.openListingReport(key);
      return;
    }
    const generation = ++listingGeneration;
    const dialog = showReportDrawer(origin);
    const body = document.getElementById('v2ReportBody');
    body.scrollTop = 0;
    body.innerHTML = '<div class="lr-loading" role="status"><b>매물 리포트를 준비하고 있어요</b><p>가격·예산·입지 근거를 모으고 있습니다.</p><div aria-hidden="true"></div><div aria-hidden="true"></div></div>';
    try {
      const report = await json(`/api/v2/listings/report?key=${encodeURIComponent(key)}`);
      if (generation !== listingGeneration || !dialog.open) return;
      const item = report.subject;
      const price = report.price || {};
      const fit = report.buyer_fit || {};
      const evidence = (report.evidence || []).map(x =>
        `${esc(x.label)} · ${esc(x.asof || '기준일 미확인')} · ${esc(x.status)}`).join('<br>');
      const costEligible = ['일반매물','급매','찐매물'].includes(item.kind)
        && !item.stale && !item.source_conflict && Number(item.asking_manwon) > 0
        && Number.isFinite(Number(item.exclusive_m2)) && Number(item.exclusive_m2) > 0
        && item.region_identity_status === 'matched' && !!item.region;
      const fundsAvailable = costEligible && /^\d{5}$/.test(item.region_code || '')
        && item.collected_at && !item.refresh_failed && !item.degraded && Number.isSafeInteger(item.asking_manwon)
        && item.asking_manwon <= 5000000 && item.exclusive_m2 <= 2000 && item.name;
      const costSlot = costEligible && typeof txCostsSlot === 'function'
        ? txCostsSlot(item.asking_manwon, item.region, null, item.exclusive_m2) : '';
      const isAuction = item.kind === '경매';
      const summary = isAuction
        ? `<section class="v2-report-section v2-report-summary" aria-label="경매 물건 먼저 확인할 내용"><h3>경매 물건, 먼저 확인할 두 가지</h3>
          <div class="v2-answer-grid"><div class="v2-answer"><span class="v2-answer-label">01 · 최저매각가</span><h4>입찰가와 다릅니다</h4>
            <b>${money(item.asking_manwon)}</b><p class="v2-muted">현재 표시된 최저매각가입니다. 감정가·시세·낙찰가나 가격 경쟁력을 뜻하지 않습니다.</p></div>
          <div class="v2-answer"><span class="v2-answer-label">02 · 권리·현금</span><h4>확인 전 판단 보류</h4>
            <p class="v2-muted">법원 서류와 점유·인수 권리, 잔금 자금 확인 전에는 권리 안전성·필요 현금·입찰가를 판단할 수 없습니다.</p></div></div></section>`
        : `<section id="lrPrice" class="v2-report-section lr-price-section" aria-label="가격 비교" tabindex="-1">
          <h3>${listingPriceHeading(price)}</h3>
          <div class="lr-verdict">${item.source_conflict
            ? '<b>원천별 호가가 달라 확인이 필요해요</b><p class="v2-muted">현재 판매 가격을 확인하기 전에는 가격 차이를 계산하지 않습니다.</p>'
            : listingPriceSummary(price, report.partial_failures, item.stale)}</div>
          ${listingPriceChart(item, price)}
          ${price.rounded_area && !item.stale && !item.source_conflict ? '<p class="v2-muted">원자료의 소수 자릿수가 달라 전용면적을 0.01㎡까지 맞춰 대조했어요.</p>' : ''}
          ${price.registry && !item.stale && !item.source_conflict ? `<p class="v2-muted">K-apt(${esc(price.registry.asof)})와 건축물대장(${esc(price.registry.checked)})에서 ${price.match_method==='project_history'?'단지명과 사업지 이력을 대조했고, 사용승인일과 세대수':price.registry.road?'도로명으로 연결한 단지의 사용승인일과 세대수':'단지 지번·사용승인일·세대수'}가 일치해요.</p>` : ''}
          ${adjustmentDetails(price, item)}
          ${listingAdjusted(price) && listingTradeSampleReady(price)
            ? `<details class="lr-adjustment"><summary>보정 전 인근 층 실거래 · ${esc(price.표본수)}건</summary>${listingTradeFacts(price)}${priceBandFacts(item, price)}</details>`
            : listingTradeSampleReady(price) ? `${priceBandFacts(item, price)}<h4 class="lr-data-title">${item.stale || item.source_conflict ? '참고 자료 · 현재 호가 비교 아님' : price.mixed_area ? '국토부 유사 면적 거래' : '국토부 동일 조건 거래'}</h4>${listingTradeFacts(price)}`
            : listingAdjusted(price) && listingFloorReference(price) ? `<p class="v2-muted">최근 6개월 ${price.mixed_area?'유사 면적 ':''}전체 층 실거래 · ${money(price.전체층참고.최저)} ~ ${money(price.전체층참고.최고)}</p>` : ''}
          </section>`;
      const actionItems = isAuction ? [
        '법원 원문에서 사건번호·매각기일·최저매각가가 최신인지 확인',
        '매각물건명세서·현황조사서·감정평가서를 직접 확인',
        '점유자·임차인·인수 가능 권리와 미납 관리비를 별도로 검토',
        '입찰보증금·잔금 기한과 자금 조달 가능 여부를 확인',
      ] : (report.next_actions || ['현재 판매 여부와 실제 호가는?', '실내 사진·향·수리 상태가 실제 동·호수와 같은가?']);
      const evidenceSection = isAuction
        ? `<details class="v2-report-more v2-report-evidence"><summary><span class="v2-report-number">01</span><span><b>아파트 거래 참고</b><small>경매 최저가·낙찰가와는 다른 자료</small></span></summary>
          <h3>국토부 매매 실거래</h3>${listingTradeFacts(price)}
          <p class="v2-muted">일반 매매 신고 거래의 참고 자료입니다. 경매 물건의 감정가·최저매각가·낙찰가와 동일한 가격 비교가 아닙니다.</p>
          ${listingComplexContext(report.complex, item)}</details>`
        : `<details class="v2-report-more v2-report-evidence"><summary>가격 변화·단지 신호·출처 더 보기</summary>
          <h3>수집 호가와 가격 변화</h3>${listingSourcePriceFacts(item)}
          <h3>단지·지역 참고 신호</h3>${listingComplexContext(report.complex, item)}
          <h3>근거와 기준일</h3><p class="v2-muted">${evidence || '근거 기준일을 확인할 수 없습니다.'}</p>
          ${enabled('contextual_explanations_enabled') ? `<div class="lr-explanation"><h3>근거를 더 쉽게 읽기</h3>
            <p class="v2-muted">위 자료만 풀어 설명합니다. 새로운 판정이나 예측은 아닙니다.</p>
            <button type="button" class="btn" data-v2-explain="easy">쉽게 설명</button>
            <button type="button" class="btn" data-v2-explain="counterevidence">반대 근거</button>
            <div id="v2ListingExplanation" role="status" aria-live="polite"></div></div>` : ''}</details>`;
      body.innerHTML = `<header class="v2-report-heading">${isAuction ? '<p class="v2-eyebrow">경매 후보 · 법원 원문 확인 전</p>' : ''}
        <h2>${esc(item.name || '매물')}</h2><p class="lr-address">${esc([item.region_sido, item.region].filter(Boolean).join(' ') || '지역 확인 필요')}</p>
        ${listingSignalHtml(item)}
        <div class="lr-heading-price"><div><span>${isAuction ? '최저매각가' : item.stale ? '지난 수집 호가' : item.source_conflict ? '확인 필요한 수집 호가' : '매매 호가'}</span><p class="v2-report-price">${money(item.asking_manwon)}</p></div>
          <div class="lr-property-facts">${item.exclusive_m2 ? `<b>전용 ${esc(item.exclusive_m2)}㎡</b><span>약 ${esc((Number(item.exclusive_m2) / 3.3058).toFixed(1))}평 · 전용 기준</span>` : ''}${item.floor != null ? `<span>${esc(item.floor)}층</span>` : ''}</div></div>
        <p class="lr-updated">${isAuction ? '자료 수집' : '호가 수집'} ${esc(item.collected_at || '날짜 확인 필요')}${item.ad_label?' · '+esc(item.ad_label):''}${item.source_record_count>1&&!item.source_conflict?' · 같은 광고 '+esc(item.source_record_count)+'건 통합':''}</p>
        <div class="lr-actions">${watchAction(item)}${isAuction
          ? '<button type="button" class="btn" id="v2AuctionCalc">내 입찰 상한 계산</button>'
          : fundsAvailable ? '<button type="button" id="v2Funds" class="btn primary">이 호가로 자금 비교</button>' : ''}</div>
        ${fundsAvailable ? '<div role="status" id="v2FundsStatus"></div>' : ''}</header>
        ${!isAuction ? `<nav class="lr-nav" aria-label="리포트 항목 바로가기">
          <button type="button" data-report-section="lrPrice">가격 비교</button><button type="button" data-report-section="lrBudget">내 예산</button>
          <button type="button" data-report-section="lrLocation">입지</button><button type="button" data-report-section="lrChecklist">체크리스트</button></nav>` : ''}
        ${summary}
        ${!isAuction ? `<section id="lrBudget" class="v2-report-section lr-budget-section" aria-label="내 예산과 부대비용" tabindex="-1">
          <h3>내 예산에 맞나요?</h3>
          <div class="lr-budget-answer">${listingBudgetSummary(item.source_conflict
            ? {status:'unknown',reason_code:'source_conflict',reason:'원천 매물 정보가 충돌해 호가와 예산 비교를 보류합니다.'}
            : item.stale ? {status:'unknown',reason_code:'asking_stale',reason:'지난 수집 호가입니다. 현재 호가를 확인한 뒤 비교해 주세요.'}
            : fit, report.partial_failures, fundsAvailable)}</div>
          ${['일반매물','급매','찐매물'].includes(item.kind) ? `<h4 class="lr-data-title">살 때 드는 돈은?</h4><p class="v2-muted">${costEligible
            ? '세금·중개비·이사·수리비까지 펼쳐서 계산해 보세요.'
            : '현재 호가·면적·지역을 먼저 확인해야 해 비용 추정을 보류합니다.'}</p>
          ` : ''}
          ${listingFinance(report)}
          ${costSlot}</section>` : ''}
        ${!isAuction ? listingHighlights(report) : ''}
        ${evidenceSection}
        ${!isAuction ? '<div class="lr-alternatives"><button type="button" class="btn" id="v2ListingCompare">매물 조건 비교에 담기</button><button type="button" class="btn" id="v2OpenCompare">조건 비교 열기</button></div>' : ''}
        <section id="lrLocation" class="v2-report-section v2-report-location" aria-label="교통 학교 생활권" tabindex="-1"><h3>교통·학교·생활권</h3>
        <p class="v2-muted">매물 표시 좌표 기준입니다. 실제 출입구·통학 배정은 확인하세요.</p>
        <div id="v2LocationResult" aria-live="polite">가까운 역과 주변 시설을 확인하고 있습니다…</div>
        <button type="button" class="btn" id="v2ListingLocation">입지 다시 확인</button>
        ${listingFieldLinks(item)}</section>
        <section id="lrChecklist" class="v2-report-section v2-report-checklist" aria-label="${isAuction ? '경매 입찰 전 확인 사항' : '중개사 확인 사항'}" tabindex="-1"><h3>${isAuction ? '입찰 전에 직접 확인할 것' : '중개사에게 확인할 것'}</h3>
          <ol>${actionItems.map(x => `<li>${esc(x)}</li>`).join('')}</ol>${isAuction ? '<p class="v2-muted">이 목록만으로 권리 안전성이나 입찰 적정성을 판단할 수 없습니다.</p>' : ''}</section>
        <details class="v2-report-more"><summary>관심 기록${isAuction ? '' : '·비교'}·리포트 저장</summary>
        <button type="button" class="btn" id="v2ListingNote">관심 이유 기록</button>
        <button type="button" class="btn" id="v2SaveReport">이 리포트 저장</button>
        <button type="button" class="btn" id="v2SavedReports">저장본 보기</button>
        <p id="v2SaveReportStatus" class="v2-muted" role="status"></p>
        <button type="button" class="btn" id="v2ListingLink">내 계정에서 열기 링크 복사</button>
        <p class="v2-muted">이 링크는 현재 수집분을 다시 조회합니다. 지금 보이는 리포트의 고정 사본은 아닙니다.</p>
        <p id="v2ListingLinkStatus" class="v2-muted" role="status"></p>
        <div class="v2-row"><b>이 리포트로 다음 확인 행동을 정할 수 있었나요?</b><p class="v2-muted">선택만 기록합니다. 매물명·가격·내 조건은 보내지 않습니다.</p>
          <button type="button" class="btn" data-v2-report-feedback="yes">네, 충분했어요</button>
          <button type="button" class="btn" data-v2-report-feedback="no">아니요, 더 필요해요</button>
          <p id="v2ReportFeedbackStatus" class="v2-muted" role="status"></p></div></details>`;
      if (costSlot && typeof hydrateTxCosts === 'function') hydrateTxCosts(body);
      revealCurrentListingMap(item);
      body.querySelector('#v2ListingNote').onclick = () => openNote('listing', key, report.report_id);
      const budgetSetup = body.querySelector('#v2BudgetSetup');
      if (budgetSetup) budgetSetup.onclick = () => {
        dialog.close();
        if (typeof window.switchTab === 'function') window.switchTab('mypage');
      };
      const explanationTarget = body.querySelector('#v2ListingExplanation');
      const currentExplanation = () => generation === listingGeneration && dialog.open;
      body.querySelectorAll('[data-v2-explain]').forEach(button => button.onclick = () =>
        askExplanation(report, {type:'listing',key,mode:button.dataset.v2Explain},
          explanationTarget, currentExplanation));
      const tabs = [...body.querySelectorAll('[data-report-section]')];
      const sections = tabs.map(tab => body.querySelector('#' + tab.dataset.reportSection));
      let jump = null;
      const markSection = () => {
        const nav = body.querySelector('.lr-nav');
        if (!nav) return;
        // Two short sections may share the same final scroll position.
        if (jump && Math.abs(body.scrollTop - jump.top) > 1) jump = null;
        const top = nav.getBoundingClientRect().bottom + Math.min(100, body.clientHeight * .2);
        const last = body.scrollTop + body.clientHeight >= body.scrollHeight - 2;
        const active = jump ? jump.index : last ? tabs.length - 1 :
          Math.max(0, sections.findLastIndex(el => el.getBoundingClientRect().top <= top));
        tabs.forEach((tab,i) => i === active ? tab.setAttribute('aria-current','location') : tab.removeAttribute('aria-current'));
      };
      body.onscroll = tabs.length ? markSection : null;
      if (tabs.length) markSection();
      tabs.forEach(button => button.onclick = () => {
        const section = body.querySelector(`#${button.dataset.reportSection}`);
        if (!section) return;
        const navHeight = body.querySelector('.lr-nav').getBoundingClientRect().height;
        body.scrollTo({top:body.scrollTop + section.getBoundingClientRect().top
          - body.getBoundingClientRect().top - navHeight - 16,behavior:'instant'});
        section.focus({preventScroll:true});
        jump = {index: tabs.indexOf(button), top: body.scrollTop};
        markSection();
      });
      const auctionCalc = body.querySelector('#v2AuctionCalc');
      if (auctionCalc) auctionCalc.onclick = () => {
        dialog.close();
        window.openCalc?.(key.slice('경매:'.length));
      };
      const funds = body.querySelector('#v2Funds');
      if (funds) funds.onclick = () => {
        const floor = Number(item.floor);
        const added = window.addManualHome({
          name: item.name, region: item.region, sido: item.region_sido,
          region_id: 'kb:' + item.region_code + '00000',
          asking: item.asking_manwon, exclusive_m2: Number(item.exclusive_m2),
          floor: Number.isInteger(floor) && floor >= 1 && floor <= 200 ? floor : null,
          adToken: item.ad_token, adLabel: item.ad_label,
          reportEvidence: comparisonPriceNote(item, price),
          priceLabel: '매물 호가 · ' + item.collected_at
        }, body.querySelector('#v2FundsStatus'));
        if (added) dialog.close();
      };
      const compareAdd = body.querySelector('#v2ListingCompare');
      if (compareAdd) compareAdd.onclick = event => {
        event.currentTarget.textContent = addCompare(key);
      };
      const compareOpen = body.querySelector('#v2OpenCompare');
      if (compareOpen) compareOpen.onclick = () => {
        dialog.close();
        listingCompareOpen();
      };
      body.querySelector('#v2ListingLink').onclick = () => copyListingLink(item.key);
      body.querySelector('#v2ListingLocation').onclick = () => loadLocation(key, generation);
      if (item.coordinate) loadLocation(key, generation);
      else body.querySelector('#v2LocationResult').textContent = '매물 표시 좌표가 없어 역·학교·시설을 연결하지 못했습니다.';
      body.querySelectorAll('[data-v2-report-feedback]').forEach(button => button.onclick = () => {
        if (generation !== listingGeneration) return;
        track(EVENTS.REPORT_TASK_FEEDBACK, {type:'listing', answer:button.dataset.v2ReportFeedback});
        body.querySelectorAll('[data-v2-report-feedback]').forEach(choice => choice.disabled = true);
        body.querySelector('#v2ReportFeedbackStatus').textContent = '의견 고맙습니다. 리포트를 다듬는 데 참고하겠습니다.';
      });
      const refreshTrades = body.querySelector('#v2RefreshTrades');
      if (refreshTrades) {
        const refresh = async () => {
          refreshTrades.disabled = true;
          const status = body.querySelector('#v2RefreshTradesStatus');
        status.textContent = '실거래 원천을 확인하고 있습니다…';
        try {
          const updated = await json('/api/v2/listings/report-enrich', {method:'POST',
            headers:{'Content-Type':'application/json'}, body:JSON.stringify({key})});
          if (typeof _laInvalidateCache === 'function') _laInvalidateCache();
          if (generation === listingGeneration && dialog.open) {
            if ((updated.partial_failures || []).some(x => x.startsWith('trade_'))) {
              status.textContent = '실거래 원천을 확인했지만 새 근거를 얻지 못했습니다. 가격 비교는 보류합니다.';
              refreshTrades.disabled = false;
            } else openListing(key, Boolean(discoveryReturn));
          }
        } catch (error) {
          if (generation === listingGeneration && dialog.open) {
            status.textContent = error.message;
            refreshTrades.disabled = false;
          }
        }
        };
        refreshTrades.onclick = refresh;
        const attemptKey = `${key}|${item.collected_at || ''}`;
        if (!item.stale && !report.price?.evidence_status && !tradeEnrichmentAttempted.has(attemptKey)) {
          if (tradeEnrichmentAttempted.size >= 128)
            tradeEnrichmentAttempted.delete(tradeEnrichmentAttempted.values().next().value);
          tradeEnrichmentAttempted.add(attemptKey);
          refresh();
        }
      }
      body.querySelector('#v2SaveReport').onclick = async event => {
        const status = body.querySelector('#v2SaveReportStatus');
        const button = event.currentTarget;
        button.disabled = true;
        status.textContent = '현재 리포트를 저장하고 있습니다…';
        try {
          await json('/api/v2/report-snapshots', {method:'POST',
            headers:{'Content-Type':'application/json'},
            body:JSON.stringify({key:item.key,report_id:report.report_id})});
          if (generation === listingGeneration && dialog.open) status.textContent = '이 시점의 리포트를 저장했습니다. 저장본 보기에서 다시 확인할 수 있습니다.';
        } catch (error) {
          if (generation === listingGeneration && dialog.open) status.textContent = error.message;
        } finally {
          if (generation === listingGeneration) button.disabled = false;
        }
      };
      body.querySelector('#v2SavedReports').onclick = () => openSavedReports(item.key);
    } catch (error) {
      if (generation === listingGeneration && dialog.open) {
        body.innerHTML = `<div class="lr-loading" role="alert"><b>리포트를 불러오지 못했어요</b><p>${esc(error.message)}</p><button type="button" class="btn" id="v2ReportRetry">다시 불러오기</button></div>`;
        body.querySelector('#v2ReportRetry').onclick = () => openListing(key, fromDiscovery);
      }
    }
  }

  async function openSavedReports(key = '', cursor = null) {
    const generation = ++listingGeneration;
    const dialog = showReportDrawer();
    const body = document.getElementById('v2ReportBody');
    body.textContent = '저장한 리포트를 불러오고 있습니다…';
    try {
      const params = new URLSearchParams();
      if (key) params.set('key', key);
      if (cursor) params.set('cursor', cursor);
      const page = await json('/api/v2/report-snapshots' + (params.size ? `?${params}` : ''));
      if (generation !== listingGeneration || !dialog.open) return;
      savedReportList = {key, items:cursor && savedReportList.key===key
        ? [...savedReportList.items, ...(page.items||[])] : (page.items||[]),
        next_cursor:page.next_cursor||null, policy:page.policy||null};
      if (generation !== listingGeneration || !dialog.open) return;
      const data=savedReportList;
      body.innerHTML = `<h2>내가 저장한 리포트</h2><p class="v2-muted">저장 당시의 근거이며 현재 판정·매물 상태는 다시 확인하세요. 내 계정에서 삭제 전까지 보관하며 공개 공유 링크는 만들지 않습니다. 삭제한 저장본도 순환 백업에는 일정 기간 남을 수 있습니다.</p>` +
        ((data.items || []).length ? data.items.map(item => `<div class="v2-row">
          <b>${esc(item.name || '매물')} · ${esc(item.kind?.startsWith('비교') ? '비교' : item.kind)}</b>
          <p class="v2-muted">${item.kind === '지역' ? 'KB 기준' : '수집'} ${esc(item.asof || '시각 미확인')} · 저장 ${esc(new Date(item.saved_at * 1000).toLocaleString('ko-KR'))}</p>
          <button type="button" class="btn" data-saved-report="${esc(item.report_id)}">당시 리포트 보기</button>
          <button type="button" class="btn" data-delete-report="${esc(item.report_id)}">저장본 삭제</button>
        </div>`).join('') : '<p>저장한 리포트가 없습니다.</p>') +
        (data.next_cursor?'<button type="button" class="btn" id="v2SavedMore">이전 저장본 더 보기</button>':'') +
        '<p id="v2SavedStatus" role="status"></p>';
      body.querySelectorAll('[data-saved-report]').forEach(button => button.onclick = () => openSavedReport(button.dataset.savedReport, key));
      const more=body.querySelector('#v2SavedMore');
      if (more) more.onclick = () => { more.disabled=true; openSavedReports(key,data.next_cursor); };
      body.querySelectorAll('[data-delete-report]').forEach(button => button.onclick = async () => {
        if (!confirm('이 리포트 저장본 하나를 삭제할까요? 삭제 후 복구할 수 없습니다.')) return;
        button.disabled = true;
        try {
          await json(`/api/v2/report-snapshots/${encodeURIComponent(button.dataset.deleteReport)}`, {method:'DELETE'});
          if (generation === listingGeneration && dialog.open) openSavedReports(key);
        } catch (error) {
          if (generation === listingGeneration && dialog.open) {
            body.querySelector('#v2SavedStatus').textContent = error.message;
            button.disabled = false;
          }
        }
      });
    } catch (error) {
      if (generation === listingGeneration) body.textContent = error.message;
    }
  }

  async function openSavedReport(reportId, listKey = '') {
    const generation = ++listingGeneration;
    const dialog = document.getElementById('v2ReportDlg');
    const body = document.getElementById('v2ReportBody');
    body.textContent = '저장본을 불러오고 있습니다…';
    try {
      const saved = await json(`/api/v2/report-snapshots/${encodeURIComponent(reportId)}`);
      if (generation !== listingGeneration || !dialog.open) return;
      const report = saved.report || {}, item = report.subject || {};
      const rows = (items, caution = false) => (items || []).map(x =>
        `<div class="v2-row${caution ? ' v2-caution' : ''}">${esc(x.text)}</div>`).join('');
      const evidence = (report.evidence || []).map(x => `${esc(x.label)} · ${esc(x.asof || '기준일 미확인')} · ${esc(x.status)}`).join('<br>');
      if (report.type === 'region') {
        const assessment = report.assessment || {};
        const previous=previousSignal({...assessment,last_published:report.last_published},report.asof);
        body.innerHTML = `<h2>저장 당시 · ${esc(item.region || '지역')} · ${previous?'직전 '+esc(historicalGradeLabel(previous.grade)):esc(assessment.display_grade || '판단 보류')}</h2>
          <p class="v2-muted">KB ${esc(report.asof || '기준일 미확인')} 기준 · 저장 ${esc(new Date(saved.saved_at * 1000).toLocaleString('ko-KR'))}</p>
          <p class="v2-caution">저장 후 바뀌지 않은 당시 판단입니다. 현재 시그널·자료 신선도·매물 가격을 뜻하지 않습니다.</p>
          <p>${previous?'새 발표를 기다리던 시점에 저장한 직전 신호입니다.':esc(assessment.summary || '당시 근거를 확인하세요.')}</p>
          <h3>당시 긍정 근거</h3>${(report.positive || []).map(reason).join('') || '<p>확인된 긍정 근거가 없습니다.</p>'}
          <h3>당시 반대 근거·한계</h3>${(report.cautions || []).map(reason).join('') || '<p>당시 별도 반대 근거가 기록되지 않았습니다.</p>'}
          <button type="button" class="btn" id="v2BackSavedReports">저장본 목록으로</button>`;
        body.querySelector('#v2BackSavedReports').onclick = () => openSavedReports(listKey);
        return;
      }
      if (report.type === 'comparison') {
        const entries = report.items || [];
        body.innerHTML = `<h2>저장 당시 · ${esc(entries.length)}개 매물 비교</h2>
          <p class="v2-caution">저장 후 바뀌지 않은 당시 비교입니다. 현재 호가·판매 여부·실거래·내 자금 상태를 뜻하지 않습니다.</p>
          <p class="v2-muted">${esc(report.basis || '당시 수집분 기준')}</p>
          ${entries.map(entry => { const listing = entry.listing || {}, price = entry.price || {};
            return `<div class="v2-row"><b>${esc(listing.name || '단지 미확인')}</b> · ${money(listing.asking_manwon)}
              <p>${esc(listing.region || '')} · ${listing.exclusive_m2 ? `${esc(listing.exclusive_m2)}㎡` : '면적 미확인'} · 수집 ${esc(listing.collected_at || '시점 미확인')}</p>
              <p>당시 가격 근거 · ${esc(listingPriceLine(price) || price['이유'] || '비교 보류')}</p></div>`;
          }).join('')}
          ${(report.cautions || []).map(text => `<p class="v2-caution">${esc(text)}</p>`).join('')}
          <p class="v2-muted">당시 미비교 항목: ${(report.unknowns || []).map(esc).join(' · ') || '기록 없음'}</p>
          <button type="button" class="btn" id="v2BackSavedReports">저장본 목록으로</button>`;
        body.querySelector('#v2BackSavedReports').onclick = () => openSavedReports(listKey);
        return;
      }
      body.innerHTML = `<h2>저장 당시 · ${esc(item.name || '매물')} · ${money(item.asking_manwon)}</h2>
        ${listingSignalHtml(item)}
        <p class="v2-muted">${esc(item.region)} · 수집 ${esc(report.asof || '시각 미확인')} · 저장 ${esc(new Date(saved.saved_at * 1000).toLocaleString('ko-KR'))}</p>
        <p class="v2-caution">이 자료는 저장 후 바뀌지 않습니다. 현재 호가·판매 여부·내 예산·시그널을 뜻하지 않습니다.</p>
        <p>${esc((report.lines || {}).cash || '자금 계산은 확인이 필요합니다.')}</p>
        <h3>당시 가격 근거</h3><div class="v2-row">${esc(listingPriceLine(report.price) || report.price?.이유 || '비교 보류')}</div>
        <h3>당시 장점</h3>${rows(report.positive) || '<p>확인된 장점이 없습니다.</p>'}
        <h3>당시 주의할 점</h3>${rows(report.cautions, true) || '<p>당시 확인된 주의 항목이 없습니다.</p>'}
        <details><summary>당시 자료와 기준일</summary><p class="v2-muted">${evidence || '자료 기준일을 확인할 수 없습니다.'}</p></details>
        <button type="button" class="btn" id="v2BackSavedReports">저장본 목록으로</button>`;
      body.querySelector('#v2BackSavedReports').onclick = () => openSavedReports(listKey);
    } catch (error) {
      if (generation === listingGeneration) body.textContent = error.message;
    }
  }

  function locationRoute(route, label) {
    if (route?.status === 'observed' && route.minutes != null && Number.isFinite(Number(route.minutes)) && Number(route.minutes) >= 0)
      return `${esc(label)} ${esc(route.destination || '')} · 약 ${esc(route.minutes)}분${route.distance_m != null ? ` · ${esc(route.distance_m)}m` : ''}`;
    return `${esc(label)} · ${esc(route?.reason || '경로를 확인하지 못했습니다.')}`;
  }

  function renderLocation(data) {
    const mobility = data.mobility || {}, school = data.school || {}, amenities = data.amenities || {};
    const zones = school.status === 'candidate' ? school.zones || [] : [];
    const schools = [...new Set(zones.flatMap(zone => (zone.schools || []).map(item => item.name).filter(Boolean)))];
    const schoolText = zones.length ? `통학구역 후보 · ${esc((schools.length ? schools : zones.map(z => z.name)).slice(0,5).join(' · '))}` :
      esc(school.reason || '통학구역 후보를 확인하지 못했습니다.');
    const places = Object.values(amenities.by_category || {}).filter(category => category.label !== '지하철역').slice(0,4).map(category => {
      const first = category.places?.[0];
      if (category.status === 'unavailable') return `<div><b>${esc(category.label || '시설')}</b><span>조회 실패</span></div>`;
      if (!first) return `<div><b>${esc(category.label || '시설')}</b><span>결과 없음</span></div>`;
      return `<div><b>${esc(category.label || '시설')}</b><span>${esc(first.name)}${first.distance_m != null ? ` · 직선 ${esc(first.distance_m)}m` : ''}</span></div>`;
    });
    const sources = (data.evidence || []).map(item => `${esc(item.label)} · ${esc(item.asof || '기준일 미확인')} · ${esc(item.status)}`);
    const walk = mobility.station_walk || {}, point = mobility.station_point || {};
    const observed = walk.status === 'observed' && Number.isFinite(Number(walk.minutes)) && walk.minutes > 0;
    const distance = observed && walk.distance_m != null && Number.isFinite(Number(walk.distance_m)) ? Number(walk.distance_m) : null;
    const straight = point.straight_distance_m != null && Number.isFinite(Number(point.straight_distance_m)) && point.straight_distance_m > 0
      ? Math.round(point.straight_distance_m) : null;
    const stationTitle = observed ? `${esc(walk.destination || point.name || '가까운 역')} · 도보 약 ${esc(walk.minutes)}분`
      : point.name ? `${esc(point.name)} · 도보시간 미확인` : '가까운 역 자료 없음';
    const stationDistance = distance != null ? `보행 경로 ${esc(distance)}m` : straight != null ? `직선 ${esc(straight)}m` : '거리 미확인';
    const walkScale = observed ? `<div class="v2-walk-scale" role="img" aria-label="역까지 도보 약 ${esc(walk.minutes)}분">
      <div class="v2-walk-track"><span style="left:${Math.min(100, Math.max(0, Number(walk.minutes) / 20 * 100))}%"></span></div>
      <div class="v2-walk-labels"><small>5분</small><small>10분</small><small>20분 이상</small></div></div>` : '';
    return `<div class="v2-location-card v2-location-station"><small>가까운 역</small><b>${stationTitle}</b>
      <p>${stationDistance} · ${esc(mobility.origin_source === 'user_marked_candidate' ? '내 출입구 후보' : '매물 표시 좌표')} 기준</p>
      ${walkScale}
      ${observed || straight != null ? '<button type="button" class="btn" id="v2ShowStationMap">지도에 표시</button>' : ''}
      <p class="v2-muted">${esc(mobility.reason || mobility.api_reason || '역과 출입구의 실제 보행 동선은 확인이 필요합니다.')}</p></div>
      <div class="v2-location-card"><small>직장까지</small><b>${mobility.work_transit
        ? locationRoute(mobility.work_transit, '저장된 직장') : '저장된 직장 위치가 없어 계산하지 않았어요'}</b>
        ${mobility.work_transit ? `<p class="v2-muted">${esc(mobility.transit_note || '실제 출퇴근 시간대는 다를 수 있습니다.')}</p>`
          : '<button type="button" class="btn" id="v2WorkSetup">직장 위치 설정</button>'}</div>
      <div class="v2-location-card"><small>학교</small><b>${schoolText}</b><p class="v2-muted">${school.boundary_near ? '통학구역 경계와 가까울 수 있습니다. ' : ''}${esc(school.coordinate_note || '실제 배정 학교는 교육청에 확인하세요.')}</p></div>
      <div class="v2-location-card"><small>생활 시설 · 가까운 순</small><div class="v2-location-places">${places.join('') || esc(amenities.reason || '주변 시설을 확인하지 못했습니다.')}</div>
      <p class="v2-muted">직선거리이며 실제 이동 동선과 영업 상태는 확인되지 않았습니다.</p></div>
      <details><summary>입지 자료 출처와 기준일</summary><p class="v2-muted">${sources.join('<br>') || '확인된 입지 자료가 없습니다.'}</p></details>`;
  }

  async function loadLocation(key, generation) {
    const body = document.getElementById('v2ReportBody');
    const host = body.querySelector('#v2LocationResult');
    const button = body.querySelector('#v2ListingLocation');
    if (!host || !button) return;
    host.textContent = '입지 자료를 확인하고 있습니다…';
    button.disabled = true;
    try {
      const data = await json(`/api/listing-location?key=${encodeURIComponent(key)}`);
      if (generation !== listingGeneration || !document.getElementById('v2ReportDlg').open) return;
      host.innerHTML = renderLocation(data);
      button.textContent = '입지 근거 다시 확인';
      try { window.showV2StationRoute?.(data); } catch (_) { /* 입지 텍스트는 지도 오류와 독립적으로 표시 */ }
      const showMap = host.querySelector('#v2ShowStationMap');
      if (showMap) showMap.onclick = () => {
        const panel = document.getElementById('v2ReportDlg');
        const previous = panel.classList.contains('v2-map-expanded');
        if (compactMap.matches) setMapExpanded(true);
        try {
          if ((!compactMap.matches || document.body.classList.contains('v2-report-map')) &&
              window.showV2StationRoute?.(data, true)) return;
        } catch (_) { /* Keep the station information readable without a map. */ }
        setMapExpanded(previous);
        showMap.textContent = '현재 지도에서 경로를 표시할 수 없습니다';
      };
      const workSetup = host.querySelector('#v2WorkSetup');
      if (workSetup) workSetup.onclick = () => {
        document.getElementById('v2ReportDlg').close();
        window.switchTab?.('mypage');
      };
    } catch (error) {
      if (generation !== listingGeneration || !document.getElementById('v2ReportDlg').open) return;
      host.textContent = error.message;
    } finally {
      if (generation === listingGeneration) button.disabled = false;
    }
  }

  async function copyListingLink(key) {
    const url = new URL(location.pathname, location.origin);
    url.searchParams.set('listing', key);
    url.hash = 'all';
    const status = document.getElementById('v2ListingLinkStatus');
    try {
      await navigator.clipboard.writeText(url.href);
      status.textContent = '링크를 복사했습니다. 같은 계정의 접근 권한이 있어야 열립니다.';
    } catch (_) {
      status.innerHTML = `<label>링크를 직접 복사하세요<input type="text" readonly value="${esc(url.href)}"></label>`;
      status.querySelector('input').select();
    }
  }

  function openInitialLink() {
    const key = new URLSearchParams(location.search).get('listing');
    if (!key) return;
    if (!/^(급매|찐매물|일반매물|청약|경매):.{1,180}$/.test(key)) return;
    openListing(key);
  }

  document.getElementById('v2ReportDlg')?.addEventListener('close', () => {
    document.getElementById('v2ReportBody').onscroll = null;
    resetReportMap();
    const returnFocus = reportReturnFocus;
    reportReturnFocus = null;
    discoveryReturn = null;
    document.getElementById('v2BackToDiscovery').hidden = true;
    requestAnimationFrame(() => window.dispatchEvent(new Event('resize')));
    requestAnimationFrame(() => {
      if (returnFocus?.isConnected && returnFocus.getClientRects().length)
        returnFocus.focus({preventScroll:true});
    });
    const url = new URL(location.href);
    if (!url.searchParams.has('listing')) return;
    url.searchParams.delete('listing');
    history.replaceState(history.state, '', url.pathname + url.search + url.hash);
  });
  document.getElementById('v2MapSpace')?.addEventListener('click', () => {
    setMapExpanded(!document.getElementById('v2ReportDlg').classList.contains('v2-map-expanded'));
    revealCurrentListingMap(mapSubject);
  });
  compactMap.addEventListener?.('change', () => {
    if (!mapSubject || !document.getElementById('v2ReportDlg').open) return;
    setMapExpanded(false);
    if (compactMap.matches) revealCurrentListingMap(mapSubject);
    else {
      window.clearReportPin?.();
      document.body.classList.remove('v2-report-map');
    }
  });
  document.getElementById('v2BackToDiscovery')?.addEventListener('click', () => {
    const context = discoveryReturn;
    if (!context) return;
    document.getElementById('v2ReportDlg').close();
    if (context.tab && typeof window.switchTab === 'function') window.switchTab(context.tab);
    const dialog = document.getElementById('v2DiscoverDlg');
    if (!dialog.open) dialog.showModal();
    syncDiscoveryCompareAction();
    const previous = [...document.querySelectorAll('#v2DiscoverResults [data-v2-listing]')]
      .find(button => button.dataset.v2Listing === context.key);
    (previous || document.getElementById('v2DiscoverForm').elements.max_price_manwon).focus();
  });
  document.addEventListener('keydown', event => {
    const report = document.getElementById('v2ReportDlg');
    if (event.key !== 'Escape' || !report?.open ||
        [...document.querySelectorAll('dialog[open]')].some(other => other !== report)) return;
    report.close();
  });
  document.getElementById('onbDlg')?.addEventListener('close', openInitialLink);

  const extraRegions = new Map();
  function showRegionPicks(){
    const host=document.getElementById('v2RegionChips');
    host.replaceChildren();
    for (const [code,label] of extraRegions){
      const button=document.createElement('button');
      button.type='button'; button.className='chip'; button.textContent=label+' ×';
      button.setAttribute('aria-label',label+' 선택 해제');
      button.onclick=()=>{ extraRegions.delete(code); showRegionPicks(); };
      host.append(button);
    }
  }

  async function loadDiscoveryRegions(requested = '', selected = []) {
    const generation = ++discoveryRegionGeneration;
    const form = document.getElementById('v2DiscoverForm');
    const field = form.elements.region_code;
    const submit = form.querySelector('[type="submit"]');
    const status = document.getElementById('v2DiscoverRegionStatus');
    const previous = requested || selected.length ? '' : field.value;
    if (requested || selected.length) extraRegions.clear();
    const allowReset = () => {
      const button = document.createElement('button');
      button.type = 'button'; button.className = 'btn'; button.textContent = '지역 조건 없이 찾기';
      button.onclick = () => {
        field.value = ''; extraRegions.clear(); showRegionPicks(); submit.disabled = false;
        status.textContent = '지역 조건을 제외하고 검색합니다.';
      };
      status.append(' ', button);
    };
    document.getElementById('v2RegionAdd').disabled=true;
    showRegionPicks();
    field.disabled = true;
    submit.disabled = true;
    status.textContent = '지역 목록을 확인하고 있습니다…';
    try {
      const data = await json('/api/v2/discovery/regions');
      if (generation !== discoveryRegionGeneration || !document.getElementById('v2DiscoverDlg').open) return;
      const options = data.regions || [];
      field.replaceChildren(new Option('전체 지역 · 선택 안 함', ''));
      for (const option of options) {
        const node = new Option(option.label, option.code);
        node.dataset.regionName = option.name;
        field.add(node);
      }
      const chosen = requested ? options.filter(option => option.name === requested || option.label === requested) :
        options.filter(option => option.code === previous);
      if (chosen.length === 1) field.value = chosen[0].code;
      field.disabled = !options.length;
      let unmatched = false;
      if (selected.length) {
        form.elements.region_mode.value='must';
        for (const key of selected) {
          const [sido, name] = JSON.parse(key);
          const matched = options.filter(o=>(!sido || (o.sido || o.label.split(' · ')[0])===sido) &&
            (o.name===name || (sido && o.name===sido+' '+name)));
          if (matched.length!==1) unmatched=true;
          else extraRegions.set(matched[0].code,matched[0].label);
        }
      }
      const missing = unmatched || ((requested || previous) && chosen.length !== 1) ||
        [...extraRegions.keys()].some(code=>!options.some(item=>item.code===code));
      for(const code of extraRegions.keys()){
        if(!options.some(item=>item.code===code)) extraRegions.delete(code);
      }
      showRegionPicks();
      document.getElementById('v2RegionAdd').disabled=field.disabled;
      submit.disabled = !!missing;
      status.textContent = !options.length ? '지역 코드가 확인되지 않아 지역 필터를 잠시 사용할 수 없습니다.' :
        missing ? '선택한 지역을 확인할 수 없습니다. 목록에서 다시 선택해 주세요.' :
        '서울·인천처럼 이름이 같은 지역도 코드로 구별합니다.';
      if (missing) allowReset();
    } catch (_) {
      if (generation !== discoveryRegionGeneration || !document.getElementById('v2DiscoverDlg').open) return;
      field.disabled = true;
      submit.disabled = !!requested || !!selected.length || extraRegions.size>0 || !!previous;
      status.textContent = '지역 목록을 불러오지 못했습니다. 다시 열어 주세요.';
      if (submit.disabled) allowReset();
    }
  }

  function openDiscovery(region = '', selected = []) {
    if (!enabled('discovery_v2_enabled')) {
      if (typeof window.focusListings === 'function') window.focusListings(region);
      else if (typeof window.switchTab === 'function') window.switchTab('all');
      if (typeof window.toast === 'function') window.toast('조건별 발견은 일시 중지됐습니다. 기본 매물 목록에서 확인해 주세요.');
      return;
    }
    discoveryGeneration++;
    const dialog = document.getElementById('v2DiscoverDlg');
    const form = document.getElementById('v2DiscoverForm');
    if (!dialog.open) dialog.showModal();
    syncDiscoveryCompareAction();
    updateDiscoveryExtraSummary();
    loadDiscoveryRegions(region,selected);
    document.getElementById('v2DiscoverResults').textContent = '조건을 입력하면 현재 수집된 매물을 비교합니다.';
    form.elements.max_price_manwon.focus();
  }

  function addCompare(key) {
    if (typeof _listingCompareKeys !== 'function' || typeof _listingCompareSave !== 'function')
      return '비교 기능을 사용할 수 없습니다';
    const keys = _listingCompareKeys();
    if (keys.includes(key)) return '이미 비교함에 있습니다';
    if (keys.length >= 3) return '비교함은 최대 3개입니다';
    _listingCompareSave([...keys, key]);
    return `비교함에 담았습니다 · ${keys.length + 1}/3`;
  }

  function syncDiscoveryCompareAction() {
    const button = document.getElementById('v2DiscoverCompare');
    if (!button) return;
    const count = typeof _listingCompareKeys === 'function' ? _listingCompareKeys().length : 0;
    button.hidden = count < 2;
    button.textContent = `선택 매물 ${count}개 비교하기`;
  }

  function updateDiscoveryExtraSummary() {
    const form = document.getElementById('v2DiscoverForm');
    const summary = document.getElementById('v2DiscoverExtraSummary');
    if (!form || !summary) return;
    const fields = ['min_area_m2', 'min_rooms', 'move_in_by', 'max_commute_minutes',
      'max_monthly_manwon', 'prefer_max_price_manwon', 'prefer_min_area_m2'];
    const active = fields.filter(name => form.elements[name].value.trim()).length +
      Number(form.elements.priority.value !== 'balanced') + Number(form.elements.include_exceeded.checked);
    summary.textContent = active ? `추가 조건 ${active}개 적용 · 수정하기` : '조건 더하기 · 면적·입주·통근 등';
  }

  function openNote(type, key, reportId) {
    noteSubject = {type, key, reportId};
    editingNote = null;
    const dialog = document.getElementById('v2NoteDlg');
    const form = document.getElementById('v2NoteForm');
    form.style.display = '';
    form.reset();
    document.getElementById('v2NoteStatus').textContent = '';
    if (!dialog.open) dialog.showModal();
    form.elements.thesis.focus();
    refreshNotes();
  }

  function openNotes() {
    noteSubject = null;
    editingNote = null;
    const dialog = document.getElementById('v2NoteDlg');
    document.getElementById('v2NoteForm').style.display = 'none';
    document.getElementById('v2NoteStatus').textContent = '';
    if (!dialog.open) dialog.showModal();
    refreshNotes();
  }

  async function refreshNotes(cursor = null) {
    if (cursor && (noteList.loading || cursor !== noteList.next_cursor)) return;
    if (!cursor) {
      noteList.generation += 1;
      noteList.next_cursor = null;
      notesCache = [];
    }
    const generation = noteList.generation;
    const subject = noteSubject && {...noteSubject};
    noteList.loading = true;
    const list = document.getElementById('v2NoteList');
    if (!cursor) list.textContent = '저장한 기록을 불러오는 중…';
    try {
      const params = new URLSearchParams();
      if (subject) {
        params.set('subject_type', subject.type);
        params.set('subject_key', subject.key);
      }
      if (cursor) params.set('cursor', cursor);
      const data = await json('/api/v2/decision-notes' + (params.size ? '?' + params : ''));
      if (generation !== noteList.generation || !document.getElementById('v2NoteDlg').open) return;
      notesCache = cursor ? [...notesCache, ...(data.notes || [])] : (data.notes || []);
      noteList.next_cursor = data.next_cursor || null;
      list.innerHTML = `<h3>저장한 판단 · ${notesCache.length}건 표시</h3>` +
        (notesCache.length ? notesCache.map(n => `<div class="v2-row">
          <b>${esc(n.subject_key)} · ${n.horizon_weeks}주 뒤 복기</b>
          <p>${esc(n.thesis)}</p><p class="v2-muted">다시 생각할 조건: ${esc(n.counter_condition)}</p>
          <button type="button" class="btn" data-note-edit="${n.id}">수정</button>
          <button type="button" class="btn" data-note-delete="${n.id}">삭제</button>
        </div>`).join('') : '<p class="v2-muted">아직 기록이 없습니다.</p>') +
        (noteList.next_cursor ? '<button type="button" class="btn" data-note-more>이전 판단 기록 더 보기</button>' : '');
      const more = list.querySelector('[data-note-more]');
      if (more) more.onclick = () => refreshNotes(noteList.next_cursor);
      list.querySelectorAll('[data-note-edit]').forEach(button => button.onclick = () => {
        const n = notesCache.find(x => x.id === Number(button.dataset.noteEdit));
        if (!n) return;
        noteList.generation += 1;
        noteList.next_cursor = null;
        list.querySelector('[data-note-more]')?.remove();
        editingNote = n;
        noteSubject = {type:n.subject_type,key:n.subject_key,reportId:n.report_id};
        const form = document.getElementById('v2NoteForm');
        form.style.display = '';
        form.elements.thesis.value = n.thesis;
        form.elements.counter_condition.value = n.counter_condition;
        form.elements.horizon_weeks.value = String(n.horizon_weeks);
        form.elements.thesis.focus();
      });
      list.querySelectorAll('[data-note-delete]').forEach(button => button.onclick = async () => {
        const id = Number(button.dataset.noteDelete);
        if (!confirm('이 판단 기록을 삭제할까요?')) return;
        try {
          await json(`/api/v2/decision-notes/${id}`, {method:'DELETE'});
          refreshNotes();
        } catch (error) {
          document.getElementById('v2NoteStatus').textContent = error.message;
        }
      });
    } catch (error) {
      if (generation !== noteList.generation || !document.getElementById('v2NoteDlg').open) return;
      if (cursor) document.getElementById('v2NoteStatus').textContent = error.message;
      else list.textContent = error.message;
    } finally {
      if (generation === noteList.generation) noteList.loading = false;
    }
  }

  async function saveNote(event) {
    event.preventDefault();
    const form = event.currentTarget;
    const status = document.getElementById('v2NoteStatus');
    if (!noteSubject) return;
    const payload = {subject_type:noteSubject.type, subject_key:noteSubject.key,
      report_id:noteSubject.reportId, thesis:form.elements.thesis.value,
      counter_condition:form.elements.counter_condition.value,
      horizon_weeks:Number(form.elements.horizon_weeks.value)};
    status.textContent = '저장 중…';
    try {
      const url = editingNote ? `/api/v2/decision-notes/${editingNote.id}` : '/api/v2/decision-notes';
      if (editingNote) payload.revision = editingNote.revision;
      await json(url, {method:editingNote ? 'PATCH' : 'POST',
        headers:{'Content-Type':'application/json'}, body:JSON.stringify(payload)});
      status.textContent = '관심 이유를 저장했습니다.';
      editingNote = null;
      form.reset();
      refreshNotes();
    } catch (error) {
      status.textContent = error.message;
    }
  }

  function discoveryCard(x, spec, commuteContext) {
    const finance = x.finance;
    const preference = x.preference || {};
    const move = x.listing.move_in;
    const moveCheck = (x.constraints || []).find(check => check.field === 'move_in_by');
    const commute = x.listing.commute;
    const commuteCheck = (x.constraints || []).find(check => check.field === 'max_commute_minutes');
    const moveText = move?.status === 'immediate' ? '원천 표시: 즉시 입주' :
      move?.status === 'dated' ? `원천 표시: ${esc(move.date)} 입주 가능` :
      move?.status === 'approximate' ? '원천이 초·중·하순 등 시기로 표시 · 날짜 확인 필요' :
      spec.move_in_by ? '입주 가능일 미확인' : '';
    const preferred = (preference.details || []).filter(p => p.status === 'matched').map(p => esc(p.label));
    const unknownPreference = (preference.details || []).filter(p => p.status === 'unknown').map(p => esc(p.label));
    const priorityLabel = {region:'지역',price:'호가',area:'면적'}[preference.priority];
    const monthly = finance && Number.isFinite(Number(finance.monthly_manwon))
      ? `${esc(finance.monthly_manwon)}만원` : '미계산';
    const cash = finance && Number.isFinite(Number(finance.cash_manwon))
      ? `${esc(finance.cash_manwon)}만원` : '미계산';
    const uncertainQuote = x.listing.asking_manwon != null && (x.listing.stale || x.listing.source_conflict);
    const quoteLabel = uncertainQuote && x.listing.source_conflict
      ? `원천 정보 충돌 · ${x.listing.stale ? '지난 수집 ' : ''}표시 호가 `
      : x.listing.stale && uncertainQuote ? '지난 수집 호가 ' : '';
    const uncertainAboveLimit = uncertainQuote && x.eligibility === 'verify' && spec.max_price_manwon
      && Number(x.listing.asking_manwon) > Number(spec.max_price_manwon);
    const hasTradeoff = x.tradeoff && x.tradeoff !== '현재 알려진 조건에서는 양보할 점을 확인하지 못했습니다.';
    const confirmed = (x.constraints || []).some(check => check.status === 'pass');
    const reasonLabel = x.eligibility === 'matched' ? '조건 부합 근거' :
      x.eligibility === 'explore' ? '탐색 단서' :
      x.eligibility === 'exceeded' && !confirmed ? '조건 초과 이유' :
      x.eligibility === 'verify' && !confirmed ? '확인 필요 이유' : '확인된 정보';
    const area = x.listing.exclusive_m2 != null ? ` · 전용 ${esc(x.listing.exclusive_m2)}㎡` : ' · 면적 미확인';
    return `<div class="v2-row${x.eligibility === 'exceeded' || x.listing.source_conflict ? ' v2-caution' : ''}" data-v2-card>
      <div class="v2-discovery-card-top"><b>${esc(x.listing.name || '이름 미확인')}</b><strong>${quoteLabel}${money(x.listing.asking_manwon)}${uncertainQuote ? ' · 현재 호가 미확인' : ''}</strong></div>
      <p class="v2-discovery-meta">${esc(x.listing.region || '지역 미확인')} · ${esc(x.listing.kind)}${area}${x.listing.rooms != null ? ` · 방 ${esc(x.listing.rooms)}개` : ''}</p>
      ${listingSignalHtml(x.listing)}
      ${moveText ? `<p>${moveText}${moveCheck?.status === 'fail' ? ' · 요청한 입주일보다 늦음' : ''}</p>` : ''}
      ${spec.max_commute_minutes ? `<p>${commute?.status === 'observed' ? `저장된 직장까지 대중교통 안내 ${esc(commute.minutes)}분${commuteCheck?.status === 'fail' ? ' · 설정한 상한 초과' : ''}` : commute?.status === 'unavailable' ? '경로 조회 실패 · 잠시 후 다시 검색해 확인하세요' : x.listing.coordinate ? '직장까지 통근 안내시간 미확인' : '매물 표시 좌표가 없어 통근 미확인'} · 실제 출입구·시간대와 다를 수 있습니다.</p>` : ''}
      ${x.eligibility === 'exceeded' ? '<p>설정한 필수 조건을 넘는 비교용 후보입니다. 구매 가능 추천이 아닙니다.</p>' : ''}
      ${finance ? `<p>자금 참고 계산: 총 월 상환 약 ${monthly} · 필요현금 약 ${cash}</p><p>${esc(finance.reason)}</p>` : ''}
      <p>${uncertainAboveLimit || x.listing.source_conflict ? '판정 보류 이유' : reasonLabel}: ${esc(x.recommendation_reason)}</p>
      ${typeof listingPriceLine==='function'&&listingPriceLine(x.listing.price_comparison)?`<p>${esc(listingPriceLine(x.listing.price_comparison))}</p>`:''}
      ${preference.total ? `<details class="v2-discovery-more"><summary>선호 기준 ${esc(preference.satisfied)}/${esc(preference.total)}개 · 자료 ${esc(preference.known)}/${esc(preference.total)}개 확인</summary><p>${priorityLabel ? `${priorityLabel} 우선(2배) · 적합도 ${esc(preference.score)}/100 · 확인도 ${esc(preference.coverage)}/100` : '선호 조건은 필수 조건을 대체하지 않습니다.'}${preferred.length ? ` · 부합: ${preferred.join('·')}` : ''}${unknownPreference.length ? ` · 미확인: ${unknownPreference.join('·')}` : ''}</p></details>` : ''}
      ${hasTradeoff ? `<p>양보할 점: ${esc(x.tradeoff)}</p>` : ''}<p>확인할 점: ${esc(commuteContext?.status === 'missing_work' && x.verify_next === '저장된 직장까지의 대중교통 경로를 확인하세요.' ? '내 정보에서 직장 위치를 먼저 저장하세요.' : x.verify_next)}</p>
      <div class="v2-discovery-actions"><button type="button" class="btn primary" data-v2-listing="${esc(x.listing.key)}">리포트 보기</button>
      ${spec.move_in_by && x.listing.kind === '일반매물' && !move ? `<button type="button" class="btn" data-v2-occupancy="${esc(x.listing.key)}">입주일 확인</button>` : ''}
      ${spec.max_commute_minutes && commuteContext?.status === 'ready' && x.listing.coordinate && !commute ? `<button type="button" class="btn" data-v2-commute="${esc(x.listing.key)}">직장 경로 확인</button>` : ''}
      <button type="button" class="btn" data-v2-compare="${esc(x.listing.key)}">비교함 담기</button>
      ${watchAction(x.listing)}</div></div>`;
  }

  function watchAction(listing) {
    return listing?.key && listing.name && typeof watchBtn === 'function' ? watchBtn(listing.key,listing.listing_aliases) : '';
  }

  async function saveComparison() {
    const button = document.getElementById('listingCompareSave');
    const status = document.getElementById('listingCompareSaveStatus');
    const keys = typeof _listingCompareKeys === 'function' ? _listingCompareKeys() : [];
    if (!button || !status || keys.length < 2 || keys.length > 3) return;
    const sameSelection = () => document.getElementById('listingCompareDlg').open &&
      _listingCompareKeys().join('\u0000') === keys.join('\u0000');
    button.disabled = true;
    status.textContent = '현재 비교 근거를 확인하고 저장하고 있습니다…';
    try {
      const options = {method:'POST',headers:{'Content-Type':'application/json'}};
      const current = await json('/api/v2/comparisons', {...options,body:JSON.stringify({keys})});
      await json('/api/v2/report-snapshots', {...options,
        body:JSON.stringify({type:'comparison',keys,report_id:current.report_id})});
      if (sameSelection())
        status.textContent = '이 시점의 비교 근거를 저장했습니다.';
    } catch (error) {
      if (sameSelection()) status.textContent = error.message;
    } finally { button.disabled = false; }
  }

  async function runDiscovery(cursor = null, feedback = '') {
    const generation = ++discoveryGeneration;
    const form = document.getElementById('v2DiscoverForm');
    const result = document.getElementById('v2DiscoverResults');
    const spec = {};
    for (const field of ['max_price_manwon', 'min_area_m2', 'min_rooms', 'max_commute_minutes', 'max_monthly_manwon',
                         'prefer_max_price_manwon', 'prefer_min_area_m2']) {
      const value = form.elements[field].value.trim();
      if (value) spec[field] = Number(value);
    }
    if (form.elements.move_in_by.value) spec.move_in_by = form.elements.move_in_by.value;
    const selectedCodes=[...new Set([...extraRegions.keys(),form.elements.region_code.value].filter(Boolean))];
    if (selectedCodes.length) spec[form.elements.region_mode.value === 'prefer' ?
      'prefer_region_code' : 'region_code'] = selectedCodes.length===1?selectedCodes[0]:selectedCodes;
    if (form.elements.priority.value !== 'balanced') spec.priority = form.elements.priority.value;
    if (form.elements.include_exceeded.checked) spec.include_exceeded = true;
    if (cursor) spec.cursor = cursor;
    if (!cursor) result.textContent = '조건에 맞는 후보를 확인하고 있습니다…';
    else result.querySelector('[data-v2-next]')?.setAttribute('disabled', '');
    try {
      const response = await fetch('/api/v2/discovery', {
        method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(spec),
      });
      if (response.status === 409) throw new Error('수집 결과가 바뀌었습니다. 다시 후보 찾기를 눌러 주세요.');
      if (response.status === 422 && cursor) throw new Error('검색 조건이 바뀌었습니다. 다시 후보 찾기를 눌러 주세요.');
      if (response.status === 422) {
        const detail = (await response.json().catch(() => ({}))).detail;
        throw new Error(typeof detail === 'string' && detail.trim() ? detail : '검색 조건을 확인하고 다시 시도해 주세요.');
      }
      if (!response.ok) throw new Error('후보를 불러오지 못했습니다. 잠시 후 다시 시도해 주세요.');
      const data = await response.json();
      if (generation !== discoveryGeneration || !document.getElementById('v2DiscoverDlg').open) return;
      if (!data.private_access) {
        result.textContent = '일반·급매 매물은 지정된 개인 계정에서만 보입니다.';
        return;
      }
      if (!cursor) {
        const regions = data.coverage?.regions || [];
        const labels = {ready:'정상',empty:'조회 0건',partial:'일부 제한',partial_empty:'일부 실패',
          stale:'지난 수집',stale_failed:'갱신 실패',unverified:'검증 대기',identity_unverified:'지역 출처 재확인 중',
          failed:'조회 실패',never_scanned:'미수집'};
        const sources = (data.sources || []).map(s => `${esc(s.kind)} ${labels[s.state] || '상태 미확인'}`).join(' · ');
        const warning = data.source_state === 'unavailable' ? '아직 수집된 원천이 없습니다. 전국 매물 0건이라는 뜻은 아닙니다.' :
          data.source_state === 'partial_empty' ? '원천 일부가 실패하거나 제한돼 0건을 확정할 수 없습니다.' :
          data.source_state === 'partial' ? '일부 원천이 실패·제한됐습니다. 아래 후보는 전체 시장이 아닙니다.' :
          data.source_state === 'empty' ? '이번 수집분은 0건입니다. 전체 시장의 매물 수는 아닙니다.' : '';
        const requested = selectedCodes.length===1
          ? [...form.elements.region_code.options].find(o=>o.value===selectedCodes[0])?.dataset.regionName : '';
        const outside = requested && regions.length && !regions.includes(requested) ?
          `<p class="v2-muted">${esc(requested)}은(는) 현재 확인된 수집 지역에 없습니다.</p>` : '';
        const financeNotice = spec.max_monthly_manwon ?
          data.finance_context?.status === 'profile_unavailable' ? '저장된 매수력을 지금 읽지 못했습니다. 월 부담은 판정하지 않습니다.' :
          data.finance_context?.status !== 'ready' ? '매수력을 설정·확정해야 월 부담을 계산할 수 있습니다.' :
          data.finance_context?.policy_status !== 'verified' ? `대출 규제·세율 최신성이 검증되지 않았습니다(${esc(data.finance_context?.policy_declared_asof || '기준일 미확인')} 기준 가정). 월 부담은 참고용이며 후보는 확인 필요로 분류됩니다.` :
          '월 부담은 입력 가정의 추정치이며 대출 승인이 아닙니다.' : '';
        const commuteNotice = spec.max_commute_minutes ?
          data.commute_context?.status === 'missing_work' ? '내 정보에서 직장 위치를 저장해야 통근 안내시간을 확인할 수 있습니다. 아직 후보를 조건 부합으로 판정하지 않습니다.' :
          data.commute_context?.status === 'profile_unavailable' ? '직장 위치를 지금 읽지 못해 통근을 판정하지 않습니다.' :
          data.commute_context?.status === 'unconfigured' ? '경로 API가 설정되지 않아 통근을 판정하지 않습니다.' :
          '통근 안내시간은 후보별 ‘직장 경로 확인’을 누를 때만 조회합니다. 매물 표시 좌표 기준이며 실제 출입구·출퇴근 시간대의 소요시간이 아닙니다.' : '';
        const hasPreference = !!(spec.prefer_region_code || spec.prefer_max_price_manwon || spec.prefer_min_area_m2);
        const priorityApplied = spec.priority === 'region' ? !!spec.prefer_region_code :
          spec.priority === 'price' ? !!spec.prefer_max_price_manwon :
          spec.priority === 'area' ? !!spec.prefer_min_area_m2 : false;
        result.innerHTML = `<p class="v2-muted">현재 수집된 ${regions.length}개 지역 · ${sources || '원천 상태 미확인'} · 전체 시장 아님</p>
          <p class="v2-muted">정렬: ${hasPreference ? '입력한 선호 충족·자료 확인도 → 수집일' : '최근 수집일'}${priorityApplied ? ' · 중요 선호 2배' : spec.priority ? ' · 선택한 중요 선호는 아직 입력되지 않아 균등 적용' : ''} · 원천 정보 충돌 후보${spec.max_price_manwon ? '와 지난 호가가 예산을 넘는 후보' : ''}는 뒤로 · 호가가 저렴하다는 이유만으로 우선하지 않습니다.</p>
          ${feedback ? `<p class="v2-row" role="status">${esc(feedback)}</p>` : ''}
          ${warning ? `<p class="v2-row v2-caution">${warning}</p>` : ''}
          ${financeNotice ? `<p class="v2-row v2-caution">${financeNotice}</p>` : ''}
          ${commuteNotice ? `<p class="v2-row v2-caution">${commuteNotice}</p>` : ''}
          ${spec.move_in_by ? '<p class="v2-row v2-caution">입주일은 상세 확인이 가능한 한방 후보를 먼저 보여 줍니다. 카드의 ‘입주일 확인’을 눌러 원천을 확인한 뒤에만 조건 부합으로 분류하며, 실제 입주는 중개사에게 다시 확인하세요.</p>' : ''}
          ${spec.max_monthly_manwon && data.finance_context?.status !== 'ready' && data.finance_context?.status !== 'profile_unavailable' ?
            '<button type="button" class="btn" data-v2-finance-setup>매수력 설정으로 이동</button>' : ''}
          ${spec.max_commute_minutes && data.commute_context?.status === 'missing_work' ?
            '<button type="button" class="btn" data-v2-work-setup>직장 위치 저장으로 이동</button>' : ''}${outside}
          <div id="v2DiscoveryGroups"></div><div id="v2DiscoveryPaging"></div>`;
      }
      const groupHost = result.querySelector('#v2DiscoveryGroups');
      const setup = result.querySelector('[data-v2-finance-setup]');
      if (setup) setup.onclick = () => { document.getElementById('v2DiscoverDlg').close(); switchTab('mypage'); };
      const workSetup = result.querySelector('[data-v2-work-setup]');
      if (workSetup) workSetup.onclick = () => {
        document.getElementById('v2DiscoverDlg').close();
        switchTab('mypage');
        document.getElementById('mpExtra').open = true;
        document.getElementById('mp_work')?.focus();
      };
      const sections = [['matched','조건 부합'],['verify','확인 필요'],['explore','탐색 후보'],
        ['exceeded','조건 초과 · 비교용']];
      for (const [name,label] of sections) {
        const rows = data.groups[name] || [];
        if (!rows.length) continue;
        let section = groupHost.querySelector(`[data-v2-group="${name}"]`);
        if (!section) {
          section = document.createElement('section');
          section.dataset.v2Group = name;
          section.innerHTML = `<h3>${label} · ${data.counts[name]}건</h3><div data-v2-items></div>`;
          groupHost.appendChild(section);
        }
        section.querySelector('[data-v2-items]').insertAdjacentHTML('beforeend', rows.map(x => discoveryCard(x, spec, data.commute_context)).join(''));
      }
      if (!groupHost.querySelector('[data-v2-card]') && data.source_state !== 'unavailable' && data.source_state !== 'partial_empty')
        groupHost.innerHTML = `<p>현재 조건의 기본 후보가 없습니다.${data.counts.exceeded && !spec.include_exceeded ? ` 조건 초과 ${esc(data.counts.exceeded)}건을 비교용으로 보려면 위 선택란을 켜세요.` : ' 가격·면적·지역을 하나씩 조정해 보세요.'}</p>`;
      if (!cursor && !data.counts.matched && data.source_state !== 'unavailable' && data.source_state !== 'partial_empty') {
        const labels = {max_price_manwon:'호가 상한',min_area_m2:'최소 전용면적',min_rooms:'최소 방 개수',move_in_by:'입주 필요일',max_commute_minutes:'통근 상한',
          max_monthly_manwon:'월 상환 상한',region_code:'필수 지역'};
        const options = Object.entries(data.single_condition_relaxations || {}).filter(([field,count]) => labels[field] && count > 0);
        if (options.length) {
          const tip = document.createElement('div');
          tip.className = 'v2-row';
          tip.innerHTML = `<b>한 조건씩 다시 보기</b><p class="v2-muted">현재 수집분에서 다른 필수 조건을 확인한 후보만 셌습니다. 조건은 자동으로 바뀌지 않습니다.</p>`
            + options.map(([field,count]) => `<button type="button" class="btn" data-v2-relax="${field}">${esc(labels[field])} 조정 시 ${esc(count)}건 확인</button>`).join('');
          groupHost.prepend(tip);
          tip.querySelectorAll('[data-v2-relax]').forEach(button => button.onclick = () => {
            const input = form.elements[button.dataset.v2Relax];
            if (input?.closest('#v2DiscoverExtra')) document.getElementById('v2DiscoverExtra').open = true;
            input?.focus();
          });
        }
      }
      const total = (data.counts.matched || 0) + (data.counts.verify || 0) + (data.counts.explore || 0)
        + (spec.include_exceeded ? data.counts.exceeded || 0 : 0);
      const shown = groupHost.querySelectorAll('[data-v2-card]').length;
      const paging = result.querySelector('#v2DiscoveryPaging');
      paging.innerHTML = `<p class="v2-muted">현재 수집분 ${total}건 중 ${shown}건 표시${!spec.include_exceeded && data.counts.exceeded ? ` · 조건 초과 ${esc(data.counts.exceeded)}건은 기본 숨김` : ''}</p>`;
      if (data.next_cursor) {
        const more = document.createElement('button');
        more.type = 'button'; more.className = 'btn'; more.dataset.v2Next = '';
        more.textContent = '다음 후보 더 보기';
        more.onclick = () => runDiscovery(data.next_cursor);
        paging.appendChild(more);
      }
      result.querySelectorAll('[data-v2-listing]').forEach(button => button.onclick = () => {
        document.getElementById('v2DiscoverDlg').close();
        openListing(button.dataset.v2Listing, true);
      });
      result.querySelectorAll('[data-v2-occupancy]').forEach(button => button.onclick = async () => {
        const name = button.closest('[data-v2-card]')?.querySelector('b')?.textContent || '선택한 매물';
        const requestedDay = spec.move_in_by;
        const requestGeneration = discoveryGeneration;
        button.disabled = true;
        button.textContent = '입주일 확인 중…';
        try {
          const response = await fetch('/api/v2/discovery/occupancy', {method:'POST',
            headers:{'Content-Type':'application/json'},body:JSON.stringify({key:button.dataset.v2Occupancy})});
          if (!response.ok) throw new Error('상세 원천을 확인하지 못했습니다. 잠시 후 다시 시도해 주세요.');
          const occupancy = await response.json();
          if (requestGeneration !== discoveryGeneration || !document.getElementById('v2DiscoverDlg').open) return;
          const exact = ['dated', 'immediate'].includes(occupancy.status) && /^\d{4}-\d{2}-\d{2}$/.test(occupancy.date || '');
          const feedback = exact && occupancy.date > requestedDay ?
            `${name}: 원천 입주 가능일 ${occupancy.date}은 요청한 ${requestedDay}보다 늦어 기본 후보에서 제외했습니다. 조건 초과 후보를 켜면 비교용으로 볼 수 있습니다.` :
            exact ? `${name}: 원천 입주 가능일 ${occupancy.date}을 확인했습니다. 실제 입주는 중개사에게 다시 확인하세요.` :
            `${name}: 원천 상세에도 정확한 입주일이 없어 확인 필요로 남겼습니다. 실제 입주일은 중개사에게 확인하세요.`;
          await runDiscovery(null, form.elements.move_in_by.value === requestedDay ? feedback : '');
        } catch (error) {
          button.textContent = error.message;
          button.disabled = false;
        }
      });
      result.querySelectorAll('[data-v2-commute]').forEach(button => button.onclick = async () => {
        const name = button.closest('[data-v2-card]')?.querySelector('b')?.textContent || '선택한 매물';
        const requestedMinutes = spec.max_commute_minutes;
        const requestGeneration = discoveryGeneration;
        button.disabled = true;
        button.textContent = '직장 경로 확인 중…';
        try {
          const response = await fetch('/api/v2/discovery/commute', {method:'POST',
            headers:{'Content-Type':'application/json'},body:JSON.stringify({key:button.dataset.v2Commute})});
          if (!response.ok) throw new Error('직장 경로를 확인하지 못했습니다. 잠시 후 다시 시도해 주세요.');
          const commute = await response.json();
          if (requestGeneration !== discoveryGeneration || !document.getElementById('v2DiscoverDlg').open) return;
          const feedback = commute.status !== 'observed' ?
            `${name}: 경로 안내시간을 확인하지 못해 확인 필요로 남겼습니다.` :
            commute.minutes > requestedMinutes ?
              `${name}: 매물 표시 좌표 기준 대중교통 안내 ${commute.minutes}분으로 설정한 ${requestedMinutes}분을 넘어 기본 후보에서 제외했습니다. 조건 초과 후보에서 비교할 수 있습니다.` :
              `${name}: 매물 표시 좌표 기준 대중교통 안내 ${commute.minutes}분입니다. 실제 출입구·출퇴근 시간대는 별도로 확인하세요.`;
          await runDiscovery(null, form.elements.max_commute_minutes.value === String(requestedMinutes) ? feedback : '');
        } catch (error) {
          button.textContent = error.message;
          button.disabled = false;
        }
      });
      result.querySelectorAll('[data-v2-compare]').forEach(button => button.onclick = () => {
        button.textContent = addCompare(button.dataset.v2Compare);
        syncDiscoveryCompareAction();
      });
      syncDiscoveryCompareAction();
    } catch (error) {
      if (generation === discoveryGeneration) {
        if (cursor) {
          const paging = result.querySelector('#v2DiscoveryPaging');
          if (paging) paging.textContent = error.message;
        }
        else result.textContent = error.message;
      }
    }
  }

  document.getElementById('v2DiscoverForm')?.addEventListener('submit', event => {event.preventDefault();runDiscovery();});
  document.getElementById('v2DiscoverForm')?.addEventListener('invalid', event => {
    for (const detail of [...(event.target.closest('#v2DiscoverExtra')?.querySelectorAll('details') || [])]) {
      if (detail.contains(event.target)) detail.open = true;
    }
    if (event.target.closest('#v2DiscoverExtra')) document.getElementById('v2DiscoverExtra').open = true;
  }, true);
  document.getElementById('v2DiscoverForm')?.addEventListener('input', updateDiscoveryExtraSummary);
  document.getElementById('v2DiscoverForm')?.addEventListener('change', updateDiscoveryExtraSummary);
  document.getElementById('v2DiscoverCompare')?.addEventListener('click', () => {
    listingCompareOpen();
  });
  document.getElementById('v2RegionAdd')?.addEventListener('click', () => {
    const field=document.getElementById('v2DiscoverForm').elements.region_code;
    if(!field.value){ field.focus(); return; }
    extraRegions.set(field.value,field.selectedOptions[0].textContent);
    field.value=''; showRegionPicks(); field.focus();
    document.getElementById('v2DiscoverRegionStatus').textContent='추가한 지역에서 함께 찾습니다. ×를 누르면 해제합니다.';
  });
  document.getElementById('v2DiscoverForm')?.elements.region_code.addEventListener('change', () => {
    document.getElementById('v2DiscoverForm').querySelector('[type="submit"]').disabled = false;
    document.getElementById('v2DiscoverRegionStatus').textContent =
      '서울·인천처럼 이름이 같은 지역도 코드로 구별합니다.';
  });
  document.getElementById('v2NoteForm')?.addEventListener('submit', saveNote);
  window.SignalV2 = {paintRegion, openListing, openSavedReports, openDiscovery, openNote, openNotes, openInitialLink, saveComparison};
  if (window._signalAppReady && !document.getElementById('onbDlg')?.open) openInitialLink();
  if (typeof selected === 'string' && selected) paintRegion(selected);
})();
