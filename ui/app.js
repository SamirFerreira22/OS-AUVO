'use strict';
const $=s=>document.querySelector(s);
const icon=name=>'<svg aria-hidden="true" viewBox="0 0 24 24" stroke="currentColor" fill="none" stroke-width="1.85" stroke-linecap="round" stroke-linejoin="round">'+icons[name]+'</svg>';
document.querySelectorAll('[data-icon]').forEach(i=>i.outerHTML=icon(i.dataset.icon));
const pdfIcon='<svg aria-hidden="true" viewBox="0 0 26 30"><path d="M5 1h10l7 7v18a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V3a2 2 0 0 1 2-2Z" fill="#fff2f0" stroke="currentColor" stroke-width="1.4"/><path d="M15 1v5a2 2 0 0 0 2 2h5" fill="#ffd4d1" stroke="currentColor" stroke-width="1.4"/><rect x="0" y="13" width="23" height="11" rx="2.4" fill="currentColor"/><text x="2.8" y="21.1" font-weight="750" font-family="Inter,Arial" font-size="8.1" fill="white">PDF</text></svg>';
const br=day=>day?day.split('-').reverse().join('/'):'—';
function escapeText(value){
  const span=document.createElement('span');
  span.textContent=value;
  return span.innerHTML;
}
const today=new Date();
function dateAgo(n){
  const date=new Date(today.getFullYear(),today.getMonth(),today.getDate()-n,12);
  return [date.getFullYear(),String(date.getMonth()+1).padStart(2,'0'),String(date.getDate()).padStart(2,'0')].join('-');
}
const defaults={start:dateAgo(6),end:dateAgo(0),ref:'done'};
const statusNames={ready:'Disponível',saved:'Baixado',pending:'Revisar nome',failed:'Erro'};
const state=r=>r.error?'failed':r.note?'pending':r.saved?'saved':'ready';
const status=r=>'<span class="status '+state(r)+'">'+statusNames[state(r)]+'</span>';
const refs={done:'Conclusão',scheduled:'Agendamento',either:'Agendamento ou conclusão'};
let criteria=null,list=[],shown=[],page=1,sort='done',direction=-1;
let saveReports=false;
const selected=new Set(),filters=new Set(),historyLog=[];
const size=5;
const target=()=>selected.size?shown.filter(r=>selected.has(r.id)):shown;
const normalize=s=>s.normalize('NFD').replace(/[\u0300-\u036f]/g,'').toLowerCase().trim();
const label=n=>n===1?'1 ordem':n+' ordens';
function compare(a,b){
  const key=r=>['done','scheduled'].includes(sort)?(r[sort]||'').split('/').reverse().join('-'):r[sort];
  return direction*key(a).localeCompare(key(b),'pt-BR',{numeric:true});
}
function search(){
  const text=normalize($('#search').value).replace(/^#/,'');
  shown=list.filter(r=>(!filters.size||filters.has(state(r)))&&normalize(r.id+' '+r.unit+' '+r.name).includes(text));
  shown.sort(compare);
  page=1;
  selected.clear();
  render();
}
function formValue(){
  return {start:$('#start').value,end:$('#end').value,ref:$('#reference').value};
}
async function operate(message,request,{animated=false,trackProgress=false}={}){
  const main=$('main'),header=$('header');
  if(main.inert)return null;
  const focused=document.activeElement;
  const toast=$('#toast');
  const overlay=$('#operationOverlay'),detail=$('#operationProgress');
  clearTimeout(timer);
  if(animated){
    toast.hidden=true;
    detail.hidden=true;
    detail.textContent='';
    overlay.hidden=false;
    $('#operationMessage').textContent=message;
  }else{
    toast.textContent=message;
    toast.hidden=false;
  }
  main.inert=header.inert=true;
  let active=true,poll;
  async function updateProgress(){
    let progress;
    try{
      progress=await window.pywebview.api.progress();
    }catch{
      // A próxima leitura pode funcionar mesmo que esta falhe.
    }
    if(!active)return;
    if(progress&&progress!==detail.textContent){
      detail.textContent=progress;
      detail.hidden=false;
    }
    poll=setTimeout(updateProgress,700);
  }
  if(trackProgress)poll=setTimeout(updateProgress,700);
  let result;
  try{
    result=await request();
  }catch{
    result={error:'Não foi possível acessar o aplicativo.'};
  }finally{
    active=false;
    clearTimeout(poll);
    overlay.hidden=true;
    toast.hidden=true;
    main.inert=header.inert=false;
    focused?.focus({preventScroll:true});
  }
  if(result?.error){
    modal('Operação interrompida','<p>'+escapeText(result.error)+'</p>');
    return null;
  }
  if(result){
    $('#folder').title=result.folder+' · Alterar destino';
    list=result.rows;
  }
  return result;
}
function fillDates(params){
  $('#start').value=params.start;
  $('#end').value=params.end;
  $('#end').setCustomValidity('');
  $('#reference').value=params.ref;
}
async function execute(params){
  fillDates(params);
  updateSelection();
  const result=await operate('Consultando ordens no Auvo',
    ()=>window.pywebview.api.query(params.start,params.end,params.ref,saveReports),{animated:true});
  if(!result)return;
  criteria={...params};
  log('Consulta',list.length);
  sort=params.ref==='scheduled'?'scheduled':'done';
  direction=-1;
  clearSearch();
  showResult(result,'Consulta concluída · '+label(list.length));
}
function showResult(result,summary){
  const report=result.report?'CSV salvo em relatorios/'+result.report:'';
  if(result.errors||result.report_error){
    const details=result.failures.map(({id,message})=>
      '<li>'+escapeText((id?'O.S. '+id+' · ':'')+message)+'</li>').join('');
    modal('Resultado da operação','<p>'+escapeText(summary)+'</p>'+
      (details?'<p>Registros com erro · '+result.errors+'</p><ul class="operation-errors">'+details+'</ul>':'')+
      (result.report_error||report?'<p class="note">'+escapeText(result.report_error||report)+'</p>':''));
  }else{
    notify(report||summary);
  }
}
function clearSearch(){
  filters.clear();
  $('#search').value='';
  $('#statuses').querySelectorAll('input').forEach(el=>el.checked=false);
  search();
}
function render(){
  const begin=(page-1)*size;
  const items=shown.slice(begin,begin+size);
  $('#rows').innerHTML=items.map(r=>`<tr data-id="${r.id}">
    <td><input type="checkbox" aria-label="Selecionar O.S. ${r.id}" ${selected.has(r.id)?'checked':''}></td>
    <td><button class="doc" data-action="detail" title="Ver detalhes">${pdfIcon}${r.id}</button></td>
    <td>${r.unit?'<span class="unit">'+escapeText(r.unit)+'</span>':''}<span class="customer">${escapeText(r.name)}</span></td>
    <td>${br(r.scheduled)}</td><td>${br(r.done)}</td>
    <td>${status(r)}</td>
    <td><div class="actions"><button class="icon" data-action="save" aria-label="Baixar PDF ${r.id}" title="Baixar PDF">${icon('Download')}</button>
    <button class="icon" data-action="detail" aria-label="Detalhes da O.S. ${r.id}" title="Ver detalhes">${icon('Ellipsis')}</button></div></td>
  </tr>`).join('');
  document.querySelectorAll('[data-sort]').forEach(b=>{
    const current=b.dataset.sort===sort;
    b.querySelector('svg')?.remove();
    b.parentElement.removeAttribute('aria-sort');
    if(current){
      b.insertAdjacentHTML('beforeend',icon(direction===1?'ArrowUp':'ArrowDown'));
      b.parentElement.setAttribute('aria-sort',direction===1?'ascending':'descending');
    }
  });
  $('#count').textContent=shown.length;
  $('#active').hidden=!filters.size;
  $('#empty').hidden=shown.length>0;
  $('#emptyTitle').textContent=criteria?'Nenhuma ordem encontrada':'Consulte um período';
  $('#reason').textContent=!criteria?'Escolha as datas e clique em Consultar.':list.length?'Tente outro termo ou limpe os filtros.':'Confira as datas e o critério de referência.';
  $('#restore').hidden=!list.length;
  $('.pager').hidden=!shown.length;
  $('#range').textContent='Exibindo '+(begin+1)+'–'+(begin+items.length)+' de '+label(shown.length);
  const pages=Math.ceil(shown.length/size);
  const jump=(n,name,txt)=>`<button data-page="${n}" aria-label="${name}" ${n<1||n>pages?'disabled':''} ${n===page?'aria-current="page"':''}>${txt}</button>`;
  let links=jump(page-1,'Página anterior',icon('ChevronLeft'));
  for(let i=Math.max(1,Math.min(page-2,pages-4));i<=Math.min(pages,Math.max(5,page+2));i++) links+=jump(i,'Página '+i,i);
  $('#pages').innerHTML=links+jump(page+1,'Próxima página',icon('ChevronRight'));
  updateSelection();
}
function updateSelection(){
  const count=selected.size;
  $('#all').disabled=$('#batch').disabled=$('#export').disabled=!shown.length;
  $('#all').checked=!!count&&count===shown.length;
  $('#all').indeterminate=!!count&&count<shown.length;
  $('#batch').innerHTML=icon('Download')+(count?'Baixar ('+count+')':'Baixar PDFs');
  const changed=criteria&&JSON.stringify(criteria)!==JSON.stringify(formValue());
  $('#notice').hidden=!count&&!changed;
  $('#notice').innerHTML=(changed?'Resultados de '+br(criteria.start)+' a '+br(criteria.end)+' · '+refs[criteria.ref]+'. ':'')+
    (count?label(count)+(count===1?' selecionada':' selecionadas')+' <button class="link" id="clear">Limpar seleção</button>':'');
}
function log(action,total){
  historyLog.unshift({action,total,params:{...criteria},time:new Date().toLocaleTimeString('pt-BR',{hour:'2-digit',minute:'2-digit'})});
}
function navigate(history){
  $('#consultation').hidden=history;
  $('#log').hidden=!history;
  $('#query').removeAttribute('aria-current');
  $('#history').removeAttribute('aria-current');
  $(history?'#history':'#query').setAttribute('aria-current','page');
  $('h1').textContent=history?'Histórico':'Ordens de serviço';
  $('#subtitle').textContent=history?'Consultas e arquivos gerados nesta sessão.':'Consulte e baixe os PDFs das ordens finalizadas no Auvo.';
  if(history&&!historyLog.length){
    $('#log').innerHTML='<p class="blank">Nenhuma consulta nesta sessão.</p>';
    return;
  }
  if(history) $('#log').innerHTML='<h2>Atividade recente</h2>'+historyLog.map(({action,params,total,time},i)=>`
    <div class="logrow">${icon(action==='Consulta'?'Search':action==='Exportação CSV'?'FileSpreadsheet':'Download')}
    <div><strong>${action} · ${label(total)}</strong><p>${br(params.start)} a ${br(params.end)} · ${refs[params.ref]}</p></div>
    <time>${time}</time><button class="btn" data-log="${i}">Refazer consulta${icon('ArrowRight')}</button></div>`).join('');
}
const dialog=$('dialog');
function modal(title,content,button='Entendi',action){
  $('#modal').innerHTML=`<div class="title"><h2 id="heading">${title}</h2><button class="icon" aria-label="Fechar" id="close">${icon('X')}</button></div>
    ${content}<div class="foot">${action?'<button class="btn" id="cancel">Cancelar</button>':''}<button class="btn main" id="confirm">${button}</button></div>`;
  $('#close').onclick=()=>dialog.close();
  if(action) $('#cancel').onclick=()=>dialog.close();
  $('#confirm').onclick=()=>{dialog.close();if(action)action()};
  dialog.showModal();
}
let timer;
function notify(text){
  clearTimeout(timer);
  $('#toast').textContent=text;
  $('#toast').hidden=false;
  timer=setTimeout(()=>$('#toast').hidden=true,3600);
}
function detail(row){
  const item=(k,v)=>'<div class="item"><span>'+k+'</span><b>'+v+'</b></div>';
  modal('O.S. '+row.id,item('Unidade',escapeText([row.unit,row.name].filter(Boolean).join(' · ')))+
    item('Agendamento',br(row.scheduled))+item('Início',br(row.start))+item('Conclusão',br(row.done))+
    item('Status do PDF',status(row))+'<p class="note">'+escapeText(row.file)+'</p>'+
    (row.note?'<p>'+escapeText(row.note)+'</p>':'')+(row.error?'<p>'+escapeText(row.error)+'</p>':''),
    icon('Download')+'Baixar PDF',()=>download([row]));
}
async function download(rows,pdfs=true){
  const ids=rows.map(row=>row.id);
  const result=await operate(pdfs?'Baixando PDFs':'Exportando CSV…',
    ()=>window.pywebview.api.process(ids,pdfs,saveReports),{animated:pdfs,trackProgress:pdfs});
  if(!result)return;
  log(pdfs?'Download de PDF':'Exportação CSV',ids.length);
  if(pdfs)selected.clear();
  const previous=page;
  const shownIds=new Set(shown.map(row=>row.id));
  shown=list.filter(r=>shownIds.has(r.id)&&(!filters.size||filters.has(state(r)))).sort(compare);
  page=Math.max(1,Math.min(previous,Math.ceil(shown.length/size)));
  render();
  showResult(result,pdfs?'PDFs válidos · '+label(ids.length-result.errors):'Exportação concluída');
}
function batch(){
  const rows=target(),pending=rows.filter(r=>r.note).length;
  modal('Baixar PDFs','<p>'+label(rows.length)+(selected.size?' na seleção.':' nos resultados filtrados.')+'</p>'+
    (pending?'<p class="note">Arquivos com nome provisório · '+pending+'</p>':'')+
    '<p>Os PDFs serão organizados por data. Arquivos válidos já existentes serão preservados.</p>',
    icon('Download')+'Baixar PDFs',()=>download(rows));
}
function toggleFilters(open){
  $('#options').hidden=!open;
  $('#filter').setAttribute('aria-expanded',String(open));
}
$('#statuses').innerHTML=Object.entries(statusNames).map(([key,value])=>'<label><input type="checkbox" value="'+key+'">'+value+'</label>').join('');
$('#statuses').onchange=({target:t})=>{if(t.checked)filters.add(t.value);else filters.delete(t.value);search()};
$('#reset').onclick=()=>{filters.clear();$('#statuses').querySelectorAll('input').forEach(el=>el.checked=false);search();toggleFilters(false);$('#filter').focus()};
$('#filter').onclick=()=>toggleFilters($('#options').hidden);
document.addEventListener('click',e=>{if(!e.target.closest('.filterBox'))toggleFilters(false)});
document.addEventListener('keydown',e=>{if(e.key==='Escape'&&!$('#options').hidden){toggleFilters(false);$('#filter').focus()}});
document.addEventListener('focusin',e=>{if(!e.target.closest('.filterBox'))toggleFilters(false)});
$('#dates').oninput=()=>{$('#end').setCustomValidity('');updateSelection()};
$('#dates').onsubmit=e=>{
  e.preventDefault();
  const params=formValue();
  if(params.start>params.end){
    $('#end').setCustomValidity('A data final deve ser igual ou posterior à inicial.');
    $('#end').reportValidity();
    return;
  }
  execute(params);
};
document.querySelectorAll('.date').forEach(el=>el.onclick=e=>{
  const input=el.querySelector('input');
  if(e.target!==input||e.offsetX<input.clientWidth-28) {
    if(input.showPicker) input.showPicker();else input.focus();
  }
});
$('#search').oninput=search;
$('#restore').onclick=()=>clearSearch();
$('#all').onchange=e=>{selected.clear();if(e.target.checked)shown.forEach(r=>selected.add(r.id));render()};
$('#rows').onchange=({target:t})=>{
  const id=t.closest('tr').dataset.id;
  if(t.checked)selected.add(id);else selected.delete(id);
  updateSelection();
};
$('#rows').onclick=e=>{
  const btn=e.target.closest('[data-action]');
  if(!btn)return;
  const row=shown.find(r=>r.id===btn.closest('tr').dataset.id);
  if(btn.dataset.action==='save'&&!row.note&&!row.error)download([row]);else detail(row);
};
$('#notice').onclick=e=>{if(e.target.id==='clear'){selected.clear();render()}};
$('#pages').onclick=e=>{
  const btn=e.target.closest('button');
  if(!btn||btn.disabled)return;
  page=Number(btn.dataset.page);
  render();
  if($('.results').getBoundingClientRect().top<0) $('.results').scrollIntoView({block:'start'});
};
document.querySelectorAll('[data-sort]').forEach(b=>b.onclick=()=>{
  direction=b.dataset.sort===sort?-direction:1;
  sort=b.dataset.sort;
  shown.sort(compare);
  page=1;render();
});
$('#query').onclick=()=>navigate(false);
$('#history').onclick=()=>navigate(true);
$('#log').onclick=e=>{
  const button=e.target.closest('[data-log]');
  if(button){execute(historyLog[button.dataset.log].params);navigate(false)}
};
$('#batch').onclick=batch;
$('#export').onclick=()=>download(target(),false);
$('#theme').onclick=()=>{
  const dark=document.documentElement.classList.toggle('dark');
  $('#theme').innerHTML=icon(dark?'Sun':'Moon');
  $('#theme').title=dark?'Ativar tema claro':'Ativar tema escuro';
  $('#theme').setAttribute('aria-label',$('#theme').title);
};

$('#help').onclick=()=>{
  modal('Como consultar as ordens',
    '<ol><li>Escolha o período e a data de referência. A opção padrão é a conclusão do atendimento.</li>'+
    '<li>Clique em <b>Consultar</b> e use a busca ou os filtros para localizar uma ordem. Clique no número para conferir o nome do arquivo.</li>'+
    '<li>Marque as ordens desejadas. Sem seleção, o download e a exportação incluem todos os resultados filtrados, em todas as páginas.</li></ol>'+
    '<p class="note">A pasta padrão é downloads. Use Destino dos arquivos para alterá-la. “Revisar nome” indica que faltam dados para nomear o PDF.</p>'+
    '<p><label><input type="checkbox" id="saveReports"> Salvar relatórios de consulta e download nesta sessão</label></p>');
  $('#saveReports').checked=saveReports;
  $('#saveReports').onchange=({target})=>{saveReports=target.checked};
};
dialog.addEventListener('click',e=>{if(e.target===dialog&&!dialog.matches(':hover'))dialog.close()});
function desktopReady(){
  $('#submit').disabled=false;
  $('#folder').hidden=false;
  $('#folder').onclick=async()=>{
    const result=await operate('Escolha o destino…',()=>window.pywebview.api.choose_folder());
    if(result){
      $('#folder span').textContent=result.folder;
      clearSearch();
    }
  };
}
fillDates(defaults);
clearSearch();
window.addEventListener('pywebviewready',desktopReady);
if(window.pywebview?.api?.choose_folder)desktopReady();
