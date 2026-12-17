// Cash inputs live only in the open dialog. No persistent storage or analytics.
(() => {
  'use strict';
  const dayOK = d => typeof d === 'string' && /^20\d\d-\d\d-\d\d$/.test(d) &&
    Number.isFinite(Date.parse(d)) && new Date(d).toISOString().slice(0,10) === d;
  const plusDays = (day,n) => dayOK(day) ? new Date(Date.parse(day)+n*86400000).toISOString().slice(0,10) : '';
  function won(raw) {
    const s=String(raw??'').trim();
    if(!/^\d{1,8}(?:\.\d{1,4})?$/.test(s))return null;
    const [integer,part='']=s.split('.');
    return Number(integer)*10000+Number(part.padEnd(4,'0'));
  }
  // Require one row in KRW. The final column must be the balance, and
  // the total must be immediately before the installment columns.
  function parseRow(text,top){
    const invalid='분양가 합계부터 잔금까지 한 행만 원 단위로 복사하세요. 금액 열의 합계를 확인해 주세요.';
    text=text.trim();
    if(!text||text.length>2048||/[\r\n]|만원|천원|억원|[−-]\s*\d|\d\.\d/.test(text))throw Error(invalid);
    const parts=text.replace(/원(?=[\s|]|$)/g,'').split(/[\s|]+/).filter(Boolean);
    if(parts.length<3||parts.length>25||parts.some(x=>! /^(?:[1-9]\d{0,2}(?:,\d{3})+|[1-9]\d{5,11})$/.test(x)))
      throw Error(invalid);
    const [price,...values]=parts.map(p=>Number(p.replace(/,/g,'')));
    if(price<1000000||price>=1e12||values.some(v=>v<10000)||values.reduce((a,b)=>a+b,0)!==price)throw Error(invalid);
    if(top&&price>top*10000)throw Error('공고 최고가를 넘습니다. 주택형과 금액 단위를 다시 확인하세요.');
    return {price,values};
  }
  function plusMonths(day,n){
    if(!dayOK(day))return '';
    const d=new Date(day), original=d.getUTCDate();
    d.setUTCDate(1);
    d.setUTCMonth(d.getUTCMonth()+n+1,0);
    d.setUTCDate(Math.min(original,d.getUTCDate()));
    return d.toISOString().slice(0,10);
  }
  const moveDue=d=>d==='입주 지정일'||d==='입주일과 지정기간 종료일 중 이른 날';
  function dueDate(due,contract,move,second) {
    if(due==='계약일')return contract;
    if(due==='계약 후 30일 이내')return plusDays(contract,30);
    if(due==='계약 후 15일 이내')return second||plusDays(contract,15);
    if(due==='계약 후 1개월')return plusMonths(contract,1);
    if(due==='계약 후 3개월')return plusMonths(contract,3);
    if(due==='2차 계약금 납부 후 2개월 이내')return plusMonths(second||plusDays(contract,15),2);
    if(moveDue(due))return move;
    return due;
  }
  // Baseline uses confirmed cash once. A later receipt never removes an earlier
  // deficit. Interim borrowing is fully repaid at closing before the new loan.
  function simulate({price, cash, payments, flows=[]}) {
    const valid=x=>Number.isSafeInteger(x)&&x>=0&&x<1e12;
    if(!valid(price)||!price||!valid(cash)||payments.length<2||payments.length>24||
       payments.some(p=>!valid(p.won)||!p.won)||payments.reduce((n,p)=>n+p.won,0)!==price)
      throw Error('납부액 합계와 분양가가 일치해야 합니다.');
    const events=[],last=payments.length-1;
    let previous='', debt=0;
    for(const [i,p] of payments.entries()){
      const loan=p.loan??0;
      if(!dayOK(p.date)&&!(i===last&&p.pending&&!p.date))
        throw Error(p.label+' 날짜를 확인하세요.');
      if(p.date && p.date<previous)throw Error('계약금부터 잔금까지 날짜 순서를 확인하세요.');
      if(!valid(loan)||loan && (p.self_pay||p.label?.includes('계약금')||!i||loan>p.won+(i===last?debt:0)))
        throw Error(p.label+' 대출 가정을 확인하세요.');
      events.push({...p,loan,repay:i===last?debt:0});
      previous=p.date;
      debt+=loan;
    }
    for(const flow of flows){
      if(!dayOK(flow.date)||!valid(flow.won)||!flow.won||!['cash','sale','expense'].includes(flow.kind))
        throw Error('추가 자금의 날짜와 금액을 모두 입력하거나 해당 줄을 삭제하세요.');
      if(flow.kind==='expense')events.push({label:'추가 비용',date:flow.date,won:flow.won,loan:0,repay:0});
    }
    events.sort((a,b)=>(a.date||'9999').localeCompare(b.date||'9999'));
    let cumulative=0, financed=0, peak=0, projected=0;
    const rows=events.map(p=>{
      cumulative+=p.won;
      financed+=p.loan-p.repay;
      if(!p.date)return {...p,cumulative,gap:null,scenario:null};
      // Assumes funds entered with the same date are available before payment.
      const available=flows.filter(f=>f.date<=p.date);
      const sum=kind=>available.filter(f=>f.kind===kind).reduce((n,f)=>n+f.won,0);
      const gap=Math.max(0,cumulative-cash-sum('cash'));
      const scenario=Math.max(0,cumulative-cash-sum('cash')-sum('sale')-financed);
      peak=Math.max(peak,gap);
      projected=Math.max(projected,scenario);
      return {...p,cumulative,gap,scenario};
    });
    return {rows,peak,projected,total:cumulative,pending:rows.some(p=>!p.date),
      first:rows.find(r=>r.gap>0),assumed:payments.some(p=>p.loan>0)||flows.some(f=>f.kind==='sale')};
  }
  if(typeof document==='undefined'){
    module.exports={simulate,won,dueDate,parseRow};
    return;
  }

  const money=n=>formatManwon(n/10000);
  const input=(key,label,opts='')=>'<label>'+esc(label)+'<input autocomplete="off" data-field="'+key+'" '+opts+'></label>';
  const amount=(key,label,val='')=>input(key,label,'type="text" inputmode="decimal" maxlength="13" placeholder="만원" value="'+esc(val)+'"');
  const date=(key,label,val='')=>input(key,label,'type="date" value="'+esc(val)+'"');
  const field=(parent,key)=>parent.querySelector('[data-field="'+key+'"]');
  function readMoney(el,optional=false){
    if(optional&&el.value.trim()==='')return 0;
    const value=won(el.value);
    if(!optional&&el.value.trim()==='')throw Error(el.parentNode.firstChild.textContent+' 입력이 필요합니다.');
    if(value===null)throw Error('금액은 만원 단위로 소수 넷째 자리까지 입력하세요.');
    return value;
  }

  function open(row){
    const doc=row.원문분석||{}, reviewed=doc.status==='reviewed';
    const type=String(row.주택형||'').trim().replace(/^0+(?=\d)/,'').replace(/^(\d+)\.\d+/,'$1');
    const structured=reviewed||doc.status==='auto';
    const contract=doc.contract||[];
    const dlg=document.createElement('dialog');
    dlg.className='ps-funding';
    dlg.setAttribute('aria-labelledby','psFundingTitle');
    const source=doc.status==='auto' ?
      (doc.lh?'LH 일반 당첨자 기본형 · ':'청약홈 납부표 자동 분석 · ')+(doc.revision?'정정공고 '+doc.revision:'모집공고 '+(doc.published||''))+
      ' · '+doc.checked.slice(0,16).replace('T',' ')+' 확인 (한국시간)' : reviewed ? (doc.revision?'정정공고 '+doc.revision:'모집공고 '+doc.published)+
      ' · 금액 '+doc.page+'쪽 · 조건 '+doc.info_pages+'쪽 · '+doc.checked.slice(0,16).replace('T',' ')+' 확인 (한국시간)' :
      ({stale:'공고 목록을 새로고침해 최신 공고를 확인하세요. 종전 납부표는 제외했습니다.',
        conflict:'공고가 변경됐습니다. 목록을 새로고침한 뒤 다시 선택하세요.',
        percentage:'원문의 납부 비율과 금액이 맞지 않아 자동 계산을 멈췄습니다. 사업주체에 금액을 확인하세요.',
        no_attachment:'청약홈 상세에서 이 공고의 PDF를 특정하지 못했습니다. 공고 링크에서 납부표를 확인하세요.',
        pending:'원문을 분석 중입니다. 잠시 뒤 계산창을 다시 열어 주세요.',
        unverified:'주택형·금액·일정을 모두 대조하지 못했습니다. 원문을 확인한 뒤 직접 입력할 수 있습니다.',
        unavailable:'청약홈 원문을 불러오지 못했습니다. 잠시 뒤 다시 열거나 직접 입력하세요.'}[doc.status]||
       '납부표 미확인 · 원문에서 계약금과 각 회차 금액을 확인해 입력하세요.');
    dlg.innerHTML='<div class="pf-head"><h2 id="psFundingTitle">납부일별 자금 계획</h2><button class="btn" type="button" data-close autofocus>닫기</button></div>'+
      '<div class="pf-body"><section><h3>'+esc(row.단지명)+' · '+esc(type)+'형</h3>'+
      '<div class="pf-source">'+esc(source)+'</div><div class="pf-links"></div></section>'+
      '<section class="pf-fields">'+(structured?'<label>층·라인별 분양가<select data-field="variant"></select></label>':
        amount('price','분양가 가정 (만원)',row.최고가||''))+
      date('contract','계약일 가정',contract[0])+'<div class="pf-move"></div>'+
      amount('cash','지금 쓸 수 있는 현금 (만원)')+'</section>'+
      '<p class="pf-note"></p><section class="pf-manual" hidden></section>'+
      '<details class="pf-flows"><summary>추가 현금·비용·매각대금 입력</summary><div></div>'+
      '<button type="button" class="btn" data-add>항목 추가</button>'+
      '<p>현재 현금과 중복 없이 납부 전에 들어오는 순액만 입력하세요. 미매각 대금은 가정에만 포함합니다.</p></details>'+
      '<details class="pf-loans"><summary>대출을 가정해 비교하기</summary><div class="pf-fields"></div>'+
      '<p>대출 승인은 별도입니다. 중도금 대출은 잔금일에 전액 상환한다고 보고, 잔금 대출은 상환분을 포함한 총액으로 입력합니다. 이자는 별도입니다.</p></details>'+
      '<section class="pf-output" role="status" aria-live="polite"></section>'+
      '<p>분양대금 기준입니다. 세금·등기·옵션 등은 추가 비용에 입력하세요. 입력값은 이 창을 닫으면 사라집니다.</p>'+
      '<section class="pf-market"></section></div>';
    const q=sel=>dlg.querySelector(sel),f=key=>field(dlg,key);
    const links=q('.pf-links');
    links.innerHTML=psNoticeLink(row);
    if(reviewed){
      const line=document.createElement('p');
      line.textContent=doc.priority+' · 온라인 '+doc.opens+'~'+doc.closes+' (한국시간)'+
        (!row.경로||row.경로.startsWith('일반 1순위')?' · '+doc.rank_one:'');
      links.before(line);
      if(doc.revision){
        const url=new URL(doc.url);
        if(url.origin==='https://www.arc-thehue.com'&&!url.username&&!url.password){
          const a=document.createElement('a');
          a.href=url.href;a.rel='noopener noreferrer';a.target='_blank';a.className='btn';
          a.textContent='정정표 '+doc.page+'쪽';links.append(a);
        }
      }
    }
    let pdfLink;
    if(doc.pdf||doc.url){
      try{
        const url=new URL(doc.pdf||doc.url);
        if(!url.username&&!url.password&&((url.origin==='https://static.applyhome.co.kr'&&url.pathname==='/ai/aia/getAtchmnfl.do')||
          (url.origin==='https://apply.lh.or.kr'&&url.pathname==='/lhapply/lhFile.do'))){
          pdfLink=document.createElement('a');
          pdfLink.href=url.href;pdfLink.target='_blank';pdfLink.rel='noopener noreferrer';pdfLink.className='btn';
          pdfLink.textContent='공고 PDF 열기';links.append(pdfLink);
        }
      }catch{}
    }
    if(structured){
      for(const [i,v] of doc.options.entries()) f('variant').add(new Option(v.label+' · '+money(v.price),String(i)));
      f('variant').value=String(doc.options.reduce((max,v,i,all)=>v.price>all[max].price?i:max,0));
    }
    if(contract.length){
      f('contract').min=contract[0];f('contract').max=contract[1];
    }
    q('.pf-note').textContent=[
      contract.length?'계약 기간 '+contract.join(' ~ ')+' · 첫날 기준으로 시작합니다.':'계약일은 원문에서 확인하세요.',
      doc.excluded?.length?'납부 비율과 금액이 다른 '+doc.excluded.join(', ')+'은 제외했습니다. 사업주체에 금액을 확인하세요.':'',
      doc.lh?'사전청약 당첨자와 마이너스옵션은 제외한 기본형입니다.':'',
      doc.fund?'주택도시기금 융자금은 대출 승인을 가정하지 않고 잔금에 합산했습니다.':'',
      structured?(doc.options.length>1?'확인된 금액 중 최고가부터 비교합니다. 층·호수 배정은 별도입니다.':''):
        (row.최고가?'청약홈 최고가를 넣었습니다. 해당 층 금액으로 바꿀 수 있습니다.':''),
    ].filter(Boolean).join(' ');
    const manual=q('.pf-manual');
    if(!structured){
      manual.hidden=false;
      manual.innerHTML='<h3>공고문 납부표 입력</h3><div class="pf-fields">'+amount('deposit','계약금 (만원)')+
        amount('balance','잔금 (만원)')+date('balanceDay','잔금일')+'</div><div class="pf-extra"></div>'+
        '<button type="button" class="btn" data-round>분할 계약금·중도금 추가</button>';
    }
    function addLine(isFlow,imported=0){
      const host=q(isFlow?'.pf-flows > div':'.pf-extra');
      const node=document.createElement('div');
      node.className='pf-line';
      node.innerHTML='<label>구분<select data-field="kind">'+(isFlow?
        '<option value="cash">확정 입금</option><option value="expense">추가 비용</option><option value="sale">미매각 대금 가정</option>':
        (imported?'<option value="">회차 선택</option>':'')+'<option value="interim">중도금</option><option value="deposit">분할 계약금</option>')+'</select></label>'+
        date('day',isFlow?'반영일':'납부일')+amount('value','금액 (만원)')+'<button class="btn" type="button">삭제</button>';
      node.querySelector('button').onclick=()=>{node.remove();if(!isFlow)loanFields();update();};
      host.append(node);
      if(imported){field(node,'value').value=imported/10000;return;}
      field(node,'kind').focus();
      if(!isFlow)loanFields();
      update();
    }
    q('[data-add]').onclick=()=>addLine(true);
    if(!structured)q('[data-round]').onclick=()=>addLine(false);
    const extra=()=>[...dlg.querySelectorAll('.pf-extra .pf-line')];
    if(!structured){
      const parser=document.createElement('details');
      parser.innerHTML='<summary>공고문에서 금액 한 줄 붙여넣기</summary>'+
        '<label>분양가 합계부터 잔금까지 · 원 단위<textarea rows="2" autocomplete="off" maxlength="2048" placeholder="400,000,000 40,000,000 360,000,000"></textarea></label>'+
        '<p>현재 주택형과 층을 확인하세요. 적용하면 기존 납부액·납부일과 대출 가정을 교체합니다.</p>'+
        '<button type="button" class="btn">금액 읽기</button><p role="status"></p>';
      manual.querySelector('h3').after(parser);
      const text=parser.querySelector('textarea'), hint=parser.querySelector('[role=status]'), read=parser.querySelector('button');
      let parsed=null;
      text.oninput=()=>{parsed=null;read.textContent='금액 읽기';hint.textContent='';};
      read.onclick=()=>{
        if(!parsed){
          try{
            parsed=parseRow(text.value,row.최고가);
            hint.textContent=money(parsed.price)+' · '+parsed.values.length+'회 납부 · 첫 회 '+money(parsed.values[0])+' · 잔금 '+money(parsed.values.at(-1));
            read.textContent='확인한 금액 적용';
          }catch(err){hint.textContent=err.message;}
          return;
        }
        f('price').value=parsed.price/10000;
        f('deposit').value=parsed.values[0]/10000;
        f('balance').value=parsed.values.at(-1)/10000;
        f('balanceDay').value='';
        q('.pf-extra').replaceChildren();
        for(const value of parsed.values.slice(1,-1))addLine(false,value);
        text.value='';text.oninput();parser.open=false;
        loanFields();update();f('deposit').focus();
      };
    }
    const variant=()=>doc.options[Number(f('variant').value)];
    function schedule(){
      if(structured)return variant().payments;
      return [{label:'계약금',due:'계약일',el:f('deposit')},...extra().map((line,i)=>({
        label:(field(line,'kind').value==='deposit'?'분할 계약금 ':'중도금 ')+(i+1),
        due:field(line,'day').value,el:field(line,'value')
      })),{label:'잔금',due:f('balanceDay').value,el:f('balance')}];
    }
    function loanFields(){
      const lines=schedule();
      q('.pf-loans > div').innerHTML=lines.map((p,i)=>p.self_pay||p.label.includes('계약금')?'':amount('loan'+i,p.label+' 대출 (만원)')).join('');
      const move=q('.pf-move');
      const balance=lines.at(-1).due;
      move.hidden=!moveDue(balance);
      if(!move.hidden&&!f('move'))move.innerHTML=date('move',balance+' 가정 (선택)');
      if(lines.some(p=>p.due==='계약 후 15일 이내')&&!f('second'))
        move.insertAdjacentHTML('beforebegin',date('second','2차 계약금 납부일 (비우면 15일째)'));
      if(structured&&pdfLink){
        const page=variant().page||doc.pdf_page||doc.page;
        pdfLink.hash='page='+page;
        pdfLink.textContent='납부표 '+page+'쪽 보기';
      }
    }
    function update(){
      const output=q('.pf-output');
      try{
        if(extra().some(line=>!field(line,'kind').value))throw Error('각 회차가 분할 계약금인지 중도금인지 선택하고 날짜를 확인하세요.');
        const day=f('contract').value;
        if(contract.length&&day&&(day<contract[0]||day>contract[1]))throw Error('공고의 계약 기간 안에서 날짜를 선택하세요.');
        const cash=f('cash').value.trim()===''?null:readMoney(f('cash'));
        const price=structured?variant().price:readMoney(f('price'));
        const second=f('second')?.value;
        if(second&&second>plusDays(day,15))throw Error('2차 계약금은 계약 후 15일 이내로 입력하세요.');
        const payments=schedule().map((p,i)=>({...p,won:p.el?readMoney(p.el):p.won,
          date:dueDate(p.due,day,f('move')?.value||'',second),pending:moveDue(p.due),
          loan:f('loan'+i)?readMoney(f('loan'+i),true):0}));
        const flows=[...dlg.querySelectorAll('.pf-flows .pf-line')].map(line=>({
          kind:field(line,'kind').value,date:field(line,'day').value,won:readMoney(field(line,'value'))}));
        const result=simulate({price,cash:cash??0,payments,flows});
        const gap=n=>n===null?'날짜 미정':n===0?'부족 없음':money(n)+' 부족';
        const scope=result.pending?'날짜가 있는 회차만 계산했습니다. 잔금은 납부일을 입력하면 반영됩니다.':'';
        output.innerHTML='<div class="pf-total"><span>납부 합계'+(result.total>price?' · 추가 비용 포함':'')+'</span><strong>'+money(result.total)+'</strong></div>'+
          (cash===null?'<p>현금을 입력하면 언제 얼마가 부족한지 계산합니다.</p>':
          '<div class="pf-summary"><div>확정 자금 기준'+(result.pending?' · 일부 일정':'')+'<b>'+
          (result.peak?'최대 '+gap(result.peak):result.pending?'날짜가 있는 회차는 부족 없음':'입력한 일정 충당 가능')+'</b>'+
          (result.first?'<span>첫 부족일 '+esc(result.first.date)+'</span>':'')+'</div>'+
          (result.assumed?'<div>대출·매각 가정 반영<b>'+(result.projected?'최대 '+gap(result.projected):result.pending?'날짜가 있는 회차는 부족 없음':'가정상 충당 가능')+'</b></div>':'')+'</div>')+
          (scope?'<p class="pf-alert">'+scope+'</p>':'')+
          '<ol>'+result.rows.map(p=>'<li><div><b>'+esc(p.label)+(p.self_pay?' · 자납':'')+'</b>'+
            '<span>'+esc(p.date||p.due)+(p.due==='계약 후 30일 이내'?'까지 · 계약 후 30일':p.pending&&p.date?' · 잔금일 가정':/개월|15일/.test(p.due)?' · '+esc(p.due)+' 가정':'')+'</span>'+
            (p.loan?'<span>대출 가정 '+money(p.loan)+'</span>':'')+(p.repay?'<span>중도금 대출 상환 '+money(p.repay)+'</span>':'')+'</div>'+
            '<div><b>'+money(p.won)+'</b>'+(cash===null?'':'<span class="'+(p.gap?'pf-alert':'')+'">확정 기준 '+gap(p.gap)+'</span>'+
              (result.assumed?'<span>가정 포함 '+gap(p.scenario)+'</span>':''))+'</div></li>').join('')+'</ol>';
      }catch(err){
        output.textContent=err.message;
      }
    }
    dlg.oninput=e=>{
      if(e.target.tagName==='TEXTAREA')return;
      if(e.target===f('variant')||e.target.closest('.pf-extra')&&e.target.dataset.field==='kind')loanFields();
      update();
    };
    loanFields();update();
    dlg.querySelector('[data-close]').onclick=()=>dlg.close();
    dlg.onclose=()=>{dlg.replaceChildren();dlg.remove();};
    document.body.append(dlg);dlg.showModal();
    if(row.원천유형==='APT'&&row.관리번호&&row.공고번호&&/^\d/.test(type)){
      const area=parseInt(type,10);
      const market=q('.pf-market');
      const btn=document.createElement('button');
      btn.className='btn';btn.type='button';btn.textContent='같은 동 전용 '+area+'㎡형 실거래 비교';
      const info=document.createElement('div'); info.setAttribute('role','status');
      market.append(btn,info);
      const controller=new AbortController();
      dlg.addEventListener('close',()=>controller.abort(),{once:true});
      btn.onclick=async()=>{
        btn.disabled=true;info.textContent='국토부 실거래를 확인하고 있습니다…';
        try{
          const params=new URLSearchParams({house:row.관리번호,notice:row.공고번호,area});
          // Each pending response has already waited up to 8s on the shared job.
          let data;
          for(let attempt=0;attempt<3;attempt++){
            const response=await fetch('/api/presale/peers?'+params,{signal:controller.signal,cache:'no-store'});
            if(!response.ok)throw Error();
            data=await response.json();
            if(!dlg.open)return;
            if(data.status!=='pending')break;
            info.textContent='최근 6개월 거래를 모으고 있습니다. 준비되면 여기에 표시됩니다.';
          }
          if(data.status==='pending'){
            info.textContent='실거래 수집이 길어지고 있습니다. 잠시 후 다시 확인하세요.';
            return;
          }
          if(data.status==='location')info.textContent='법정동이 분명하지 않아 주변 가격을 비교하지 않았습니다.';
          else if(data.status==='insufficient')info.textContent=data.dong+' 전용 '+data.area+'㎡형 · '+data.since+' ~ '+data.through+' 중개거래가 단지별 3건 미만입니다.';
          else if(data.status==='ready'){
            info.innerHTML='<p>'+esc(data.dong)+' · 전용 '+data.area+'㎡ 이상 '+(data.area+1)+'㎡ 미만 · '+esc(data.since)+' ~ '+esc(data.through)+
              ' 국토부 중개거래 중앙값 · 연식과 층 차이는 반영하지 않았습니다.</p>'+
              data.items.map(item=>'<div class="pf-total"><span>'+esc(item.name)+' · '+item.count+'건 · 최근 '+esc(item.through)+'</span><b>'+formatManwon(item.median)+'</b></div>').join('');
          }else throw Error();
        }catch{if(dlg.open)info.textContent='실거래를 확인하지 못했습니다. 잠시 후 다시 시도하세요.';}
        finally{btn.disabled=false;}
      };
    }
  }
  function button(row){
    const el=document.createElement('button');
    el.type='button';el.className='btn pf-open';el.textContent='납부 일정·자금 계산';
    el.onclick=async e=>{
      e.stopPropagation();
      const {원천유형:source,관리번호:house,공고번호:notice,모델번호:model}=row;
      if(!source||!house||!notice||!model){open(row);return;}
      const params=new URLSearchParams({source,house,notice,model});
      const original=el.textContent;
      el.disabled=true;el.textContent='원문 확인 중…';el.setAttribute('aria-busy','true');
      let doc;
      const controller=new AbortController();
      const timer=setTimeout(()=>controller.abort(),24000);
      try{
        for(let attempt=0;attempt<4&&el.isConnected;attempt++){
          const response=await fetch('/api/presale/document?'+params,{signal:controller.signal,cache:'no-store'});
          if(!response.ok)throw Error();
          doc=await response.json();
          if(doc.status!=='pending')break;
        }
        if(['auto','reviewed'].includes(doc.status)&&
           (doc.name!==row.단지명||doc.model_type?.trim()!==row.주택형?.trim()||doc.high!==Math.floor(row.최고가)||
            (row.원문분석?.edition&&row.원문분석.edition!==doc.edition)))
          doc={status:'conflict'};
      }catch{doc={status:'unavailable'};}
      finally{
        clearTimeout(timer);el.disabled=false;el.textContent=original;el.removeAttribute('aria-busy');
      }
      if(el.isConnected&&el.getClientRects().length&&!document.querySelector('dialog.ps-funding[open]'))
        open({...row,최고가:['conflict','stale'].includes(doc.status)?null:row.최고가,원문분석:doc});
    };
    return el;
  }
  window.addEventListener('pagehide',()=>document.querySelector('dialog.ps-funding[open]')?.close());
  window.psFunding={button};
})();
