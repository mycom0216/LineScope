'use strict';
// 서버가 제공하는 기준 데이터와 사용자의 검색·페이지·임계값 실험 상태를 분리한다.
const $ = (s) => document.querySelector(s);
const $$ = (s) => Array.from(document.querySelectorAll(s));
const root = $('#app');
const states = { all: '전체', open: '미처리', review: '검토 중', closed: '완료' };
const sensors = {
  air: ['공기 온도', 'K'],
  process: ['공정 온도', 'K'],
  rpm: ['회전 속도', 'rpm'],
  torque: ['토크', 'N·m'],
  wear: ['공구 사용', '분'],
};
const count = (n) => n.toLocaleString('ko-KR');
const pct = (n) => (100 * n).toFixed(1) + '%';
const score = (n) => (100 * n).toFixed(2);
// 메모·제품명은 데이터로만 취급한다. 템플릿 안에 들어갈 때 HTML 태그나 속성으로 바뀌지 않도록 처리한다.
const esc = (x) =>
  String(x).replace(
    /[&<>"']/g,
    (ch) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[ch],
  );
const pill = (key) => `<span class="pill ${key}">${states[key]}</span>`;
const tags = {
  signal: 'M3 12h5l3-9 4 18 3-9h3',
  alert: 'M12 4 2 20h20L12 4ZM12 10v4m0 3v.1',
  clock: 'M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0M12 7v6l3 2',
  check: 'M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0M8 12l3 3 5-6',
  download: 'M12 3v12m-5-5 5 5 5-5M4 16v4h16v-4',
  refresh: 'M20 4v6h-6m6 0a8 8 0 1 0 0 5',
};
const icon = (key) =>
  `<svg aria-hidden="true" width="19" height="19" viewBox="0 0 24 24"><path d="${tags[key]}" fill="none" stroke="currentColor" stroke-width="1.85" stroke-linejoin="round" stroke-linecap="round"/></svg>`;
// 카드의 숫자와 단위를 분리해 CSS가 숫자의 자릿수에 상관없이 일관된 서식을 적용하도록 한다.
const metric = (label, n, unit, foot, key) =>
  `<div class="metric"><div class="ic">${icon(key)}</div><div class="label">${label}</div><strong>${n}</strong><small>${unit}</small><p>${foot}</p></div>`;
let data,
  selected,
  section,
  toastTimer,
  detailRequest = 0;
let statusFilter = 'all',
  block = null,
  find = '',
  page = 0;
const size = 7;

// 빠르게 여러 동작을 할 경우 이전 타이머가 다음 안내를 너무 일찍 숨기지 않도록 취소한다.
function notify(msg) {
  const el = $('#toast');
  el.textContent = msg;
  el.classList.add('show');
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => el.classList.remove('show'), 4600);
}
// 서버가 잘못된 응답을 반환해도 사용자 메모나 내부 경로를 그대로 오류창에 출력하지 않는다.
async function api(path, body, raw = false) {
  const response = await fetch(
    '/api/' + path,
    body === undefined
      ? {}
      : {
          method: 'POST',
          headers: { 'Content-Type': raw ? 'text/csv' : 'application/json', 'X-LineScope': '1' },
          body: raw ? body : JSON.stringify(body),
        },
  );
  if (response.ok) return response.json();
  const error = await response.json().catch(() => ({}));
  const e = new Error(
    typeof error.detail === 'string' ? error.detail : '요청 실패. 서버 상태를 확인하세요.',
  );
  e.status = response.status;
  throw e;
}
function title(name, desc, buttons = '') {
  return `<div class="title"><div><h1>${name}</h1><p>${desc}</p></div><div class="actions">${buttons}</div></div>`;
}
// 기계 그림은 센서의 관측 대상에 대한 개념도다. 가상의 설비 이름이나 실시간 상태는 붙이지 않는다.
function motor() {
  return `<svg viewBox="0 0 216 163" aria-hidden="true"><g stroke-linejoin="round" stroke-linecap="round">
  <g fill="none" stroke="#55b7aa" opacity=".43" stroke-dasharray="3 5"><path d="M8 127 201 35M104 15v134M10 94l160 59M96 17l106 43"/><ellipse cx="112" cy="97" rx="97" ry="50"/></g>
  <path fill="#183d45" stroke="#6ac9b9" d="m44 112 38-20 105 20-65 41z"/><path fill="#37796f" stroke="#9cddcc" d="m44 109 59-28 84 29-65 37z"/>
  <g transform="rotate(-24 111 85)" stroke="#99e6d3" stroke-width="1.4"><path fill="#24555b" d="M70 47h93c39 0 39 77 0 77H70z"/>
  ${Array.from({ length: 8 }, (_, i) => `<path fill="#205055" d="M${83 + i * 10} 47c40 0 40 77 0 77"/>`).join('')}
  <path d="M90 43l13-10h33l-10 10z" fill="#46897d"/><path d="M90 43h36v19H90z" fill="#19484d"/><path d="M126 43l10-10v19l-10 10z" fill="#36766c"/>
  <ellipse cx="70" cy="85.5" rx="31" ry="38.5" fill="#2c6763"/><ellipse cx="70" cy="85.5" rx="23" ry="30.5" fill="#133f48"/>
  <ellipse cx="70" cy="85.5" rx="13.5" ry="18" fill="#368478"/><path d="M70 76H28v19h42c11 0 11-19 0-19" fill="#21535b"/><path d="M28 81h44"/><ellipse cx="28" cy="85.5" rx="7.5" ry="9.5" fill="#65b5a3"/></g>
  <path d="M124 39l20-22h43M86 108l-21 32H26" fill="none" stroke="#78eccc"/><g fill="#7df0c9"><circle cx="124" cy="39" r="4"/><circle cx="86" cy="108" r="4"/></g></g></svg>`;
}

// 경보는 상태와 무관하게 작업 목록에 남는다. 따라서 처리 후 늘어나는 것은 완료 수이고 전체 경보 수는 유지된다.
function drawBoard() {
  const cases = data.cases,
    done = cases.filter((c) => c.status === 'closed').length;
  const pending = cases.filter((c) => c.status === 'open').length;
  root.innerHTML =
    title(
      '설비 점검 현황',
      '테스트 관측 8,001–10,000번 · 점수는 100점 만점이며 고장 확률과 다릅니다.',
      `<button id="reload">${icon('refresh')}새로고침</button><a class="button primary" href="/api/reviews.csv">${icon('download')}점검 CSV</a>`,
    ) +
    `<div class="metrics">
    ${metric('전체 관측', count(data.rows.length), '건', '평가용 센서 기록', 'signal')}
    ${metric('점검 경보', cases.length, '건', `점수 ${score(data.report.boost.threshold)} 이상`, 'alert')}
    ${metric('미처리', pending, '건', `검토 중 ${cases.length - pending - done}건`, 'clock')}
    ${metric('점검 완료', done, '건', `전체 경보의 ${pct(done / cases.length)}`, 'check')}</div>
    <div class="layout"><div class="stack">
    <section class="card chart"><div class="card-head"><h2>관측 구간별 경보</h2><div class="legend"><span class="swatch"></span>경보 수 · 50건 단위</div></div>
    <div id="bars"></div></section>
    <section class="card tablecard"><div class="card-head"><h2>점검 목록 <span id="total" class="fine"></span></h2><small>위험 점수 높은 순</small></div>
    <div class="filters"><div class="tabs">${Object.entries(states)
      .map(([k, v]) => `<button data-status="${k}">${v}</button>`)
      .join('')}</div>
    <input id="find" type="search" aria-label="UDI 또는 제품 ID 검색" placeholder="UDI 또는 제품 ID" maxlength="32"></div>
    <div id="list"></div></section></div>
    <aside id="detail" class="card detail"></aside></div>`;
  $('#find').value = find;
  $('#find').oninput = (e) => {
    find = e.target.value;
    page = 0;
    drawTable();
  };
  $$('.tabs button').forEach(
    (b) =>
      (b.onclick = () => {
        statusFilter = b.dataset.status;
        page = 0;
        drawTable();
      }),
  );
  $('#reload').onclick = () => load(true);
  drawChart();
  drawTable();
}

// 구간의 시작과 끝은 양쪽 모두 포함한다. 가장 큰 구간에만 숫자를 붙여 좁은 화면에서도 읽히게 한다.
function drawChart() {
  const bins = Array(40).fill(0);
  data.cases.forEach((c) => bins[Math.floor((c.udi - 8001) / 50)]++);
  const peak = Math.max(...bins),
    high = Math.ceil((peak + 1) / 4) * 4;
  const label = (i) => `${count(8001 + i * 50)}–${count(8050 + i * 50)}번 · 경보 ${bins[i]}건`;
  $('#bars').innerHTML =
    `<div class="plot">${[0, 1, 2, 3, 4].map((i) => `<div class="gridline" style="bottom:${i * 25}%"><span>${(high * i) / 4}</span></div>`).join('')}
    ${bins.map((n, i) => `<button class="bar ${n === peak ? 'peak' : ''} ${n === 0 ? 'zero' : ''} ${i === block ? 'sel' : ''}" data-bin="${i}" aria-label="${label(i)}" aria-pressed="${i === block}"><i style="height:${(100 * n) / high}%"></i>${n === peak ? `<b style="bottom:${(100 * n) / high}%">${n}</b>` : ''}</button>`).join('')}</div>
    <div class="axis"><span>8,001</span><span>8,500</span><span>9,000</span><span>9,500</span><span>10,000</span></div>
    <div class="chart-foot"><span id="chartInfo"></span><button class="link" id="clear">${block === null ? '최다 구간 보기' : '전체 구간 보기'}</button></div>`;
  const hint = () =>
    ($('#chartInfo').textContent =
      block === null ? '최다 구간　' + label(bins.indexOf(peak)) : label(block));
  hint();
  const change = (i) => {
    block = i;
    page = 0;
    drawChart();
    drawTable();
  };
  $$('.bar').forEach((b) => {
    const i = +b.dataset.bin;
    b.onmouseenter = b.onfocus = () => ($('#chartInfo').textContent = label(i));
    b.onmouseleave = b.onblur = hint;
    b.onclick = () => change(block === i ? null : i);
  });
  $('#clear').onclick = () => change(block === null ? bins.indexOf(peak) : null);
}
// 구간·상태·검색어의 교집합을 먼저 계산하고 일곱 건 단위로 잘라 낸다. 필터가 바뀌면 첫 페이지로 이동한다.
function drawTable() {
  const filtered = data.cases.filter(
    (c) =>
      (statusFilter === 'all' || c.status === statusFilter) &&
      (block === null || Math.floor((c.udi - 8001) / 50) === block) &&
      (c.product + ' ' + c.udi).toLowerCase().includes(find.trim().toLowerCase()),
  );
  const pages = Math.max(1, Math.ceil(filtered.length / size));
  page = Math.min(page, pages - 1);
  const shown = filtered.slice(page * size, page * size + size);
  $$('.tabs button').forEach((b) => b.classList.toggle('active', b.dataset.status === statusFilter));
  $('#total').textContent = filtered.length + '건';
  // 이전 페이지의 선택이 보이지 않을 때는 새 첫 항목을 선택한다. 빈 결과에서는 상세 메모도 지워 잘못 저장하는 일을 막는다.
  if (!shown.some((c) => c.udi === selected)) selected = shown[0]?.udi;
  if (!shown.length) {
    $('#list').innerHTML =
      '<div class="empty">조건에 맞는 경보가 없습니다. <button id="reset">조건 해제</button></div>';
    $('#reset').onclick = () => {
      block = null;
      find = '';
      statusFilter = 'all';
      drawBoard();
    };
  } else {
    $('#list').innerHTML =
      `<div class="scroll"><table><thead><tr><th>UDI</th><th>제품 ID</th><th>점수</th><th class="hide-sm">회전 속도</th><th class="hide-md">토크</th><th>상태</th></tr></thead><tbody>${shown
        .map(
          (
            c,
          ) => `<tr data-id="${c.udi}" class="${c.udi === selected ? 'active' : ''}"><td><button aria-label="관측 ${c.udi} 상세" class="num">${c.udi}</button></td>
      <td class="num">${esc(c.product)}</td><td class="num"><span class="track"><i style="width:${score(c.score)}%"></i></span>${score(c.score)}</td>
      <td class="hide-sm">${count(c.rpm)} <span class="unit">rpm</span></td><td class="hide-md">${c.torque} <span class="unit">N·m</span></td>
      <td>${pill(c.status)}</td></tr>`,
        )
        .join('')}</tbody></table></div>
      <div class="pager"><small>${page * size + 1}–${page * size + shown.length} / ${filtered.length}건</small>
      <div class="actions"><button id="prev" ${page === 0 ? 'disabled' : ''}>이전</button><small>${page + 1} / ${pages}</small><button id="next" ${page + 1 === pages ? 'disabled' : ''}>다음</button></div></div>`;
    $('#prev').onclick = () => {
      page--;
      drawTable();
    };
    $('#next').onclick = () => {
      page++;
      drawTable();
    };
    $$('tr[data-id]').forEach(
      (tr) =>
        (tr.onclick = () => {
          selected = +tr.dataset.id;
          drawTable();
          if (innerWidth < 851) $('#detail').scrollIntoView({ block: 'start' });
        }),
    );
  }
  detail(shown.find((c) => c.udi === selected));
}
async function detail(c) {
  // 사용자가 행을 빠르게 바꾸면 먼저 보낸 요청이 나중에 도착할 수 있다. 현재 선택의 응답만 사용한다.
  const ticket = ++detailRequest;
  const area = $('#detail');
  if (!c) {
    area.innerHTML = '<p class="empty">왼쪽 목록에서 경보를 선택하세요.</p>';
    return;
  }
  area.innerHTML = `<div class="banner">${motor()}${pill(c.status)}
      <h2>UDI ${c.udi}</h2><p>${esc(c.product)}　·　${c.kind} 등급</p><strong>${score(c.score)}</strong> <small>점</small></div>
    <div class="inner"><div class="card-head"><h2>센서 측정값</h2><small>세로선은 학습 중앙값</small></div>
    <div class="sensors">${Object.entries(sensors)
      .map(([k, [name, u]]) => {
        const stats = data.report.reference[k];
        // 기준선과 측정값을 동일한 학습 최솟값~최댓값 비율로 그린다. 단위가 다른 센서를 직접 비교하지 않는다.
        const scale = (n) => (100 * (n - stats.min)) / (stats.max - stats.min);
        return `<div class="sensor"><span>${name}</span><div class="range" style="--ref:${scale(stats.median)}%;--v:${scale(c[k])}%" title="학습 중앙값 ${stats.median} ${u}"></div><b>${count(c[k])} <span class="unit">${u}</span></b></div>`;
      })
      .join('')}</div><div class="rule"></div>
    <div class="card-head"><h3><label for="note">점검 메모</label></h3><button class="link" id="useRow">센서값으로 분석 ↗</button></div>
    <textarea id="note" placeholder="확인한 내용과 다음 조치를 남기세요." maxlength="300"></textarea>
    <button class="primary full" id="save">${{ open: '검토 시작', review: '점검 완료', closed: '다시 검토' }[c.status]}</button>
    <div class="rule"></div><details ${c.version ? 'open' : ''}><summary>변경 이력 ${c.version}건</summary><div id="log" class="history"></div></details></div>`;
  $('#useRow').onclick = () => {
    labSample = c;
    location.hash = 'lab';
  };
  $('#save').onclick = async (e) => {
    const note = $('#note').value.trim();
    if (!note) {
      notify('점검 메모를 먼저 입력하세요.');
      $('#note').focus();
      return;
    }
    e.target.disabled = true;
    try {
      // 조회한 버전으로만 갱신한다. 충돌이 나도 자동으로 재전송하지 않는다.
      const changed = await api('cases/' + c.udi, {
        status: c.status === 'review' ? 'closed' : 'review',
        version: c.version,
        note,
      });
      data.cases = data.cases.map((row) => (row.udi === c.udi ? changed : row));
      if (section === 'board') drawBoard();
      notify(`UDI ${c.udi} · ${states[changed.status]} 상태로 저장했습니다.`);
    } catch (err) {
      e.target.disabled = false;
      if (err.status === 409) await load();
      notify(err.message);
    }
  };
  try {
    // 이력은 선택한 경보만 별도 요청한다. 점검 목록을 로드할 때 49개 이력 요청을 반복하지 않는다.
    const list = await api(`cases/${c.udi}/history`);
    if (ticket !== detailRequest || section !== 'board') return;
    $('#log').innerHTML = list.length
      ? `<ul>${list.map((h) => `<li>${pill(h.status)} <small>${new Date(h.at).toLocaleString('ko-KR')}</small><div>${esc(h.note)}</div></li>`).join('')}</ul>`
      : '<p>아직 저장된 메모가 없습니다.</p>';
  } catch (err) {
    notify(err.message);
  }
}

// 이 화면의 임계값은 지역 변수다. 실험 결과가 점검 DB의 상태를 바꾸지 않도록 POST를 하지 않는다.
function validation() {
  const r = data.report;
  root.innerHTML =
    title('모델 검증', 'UCI AI4I 2020 · 현재 관측의 고장 여부 분류 · 테스트 데이터 2,000건') +
    `<div class="layout">
    <div class="stack"><section class="card">
    <div class="card-head"><h2>경보 기준 실험</h2><button id="default">기준값 복원</button></div>
    <label for="threshold">점수가 <strong id="th"></strong>점 이상인 관측을 경보로 분류</label>
    <input id="threshold" class="slider" type="range" min="1" max="999" value="${Math.round(r.boost.threshold * 1000)}">
    <div class="matrix" id="matrix"></div><div class="note" id="compare"></div>
    <p class="fine spaced">실험값은 이 화면에서만 적용됩니다. 점검 목록과 저장된 업무 이력은 유지됩니다.</p></section>
    <section class="card tablecard"><div class="card-head"><h2>모델별 테스트 결과</h2><small>검증 세트에서 선택한 기준값 적용</small></div>
    <div class="scroll"><table><thead><tr><th>모델</th><th>탐지</th><th>오탐</th><th>미탐</th><th>정밀도</th><th>재현율</th><th>F1</th></tr></thead><tbody>
    ${[
      ['항상 정상', r.always_normal],
      ['로지스틱 회귀', r.logistic.test],
      ['그래디언트 부스팅', r.boost.test],
    ]
      .map(
        ([name, m]) =>
          `<tr><td>${name}</td><td>${m.tp}</td><td>${m.fp}</td><td>${m.fn}</td><td>${m.alerts ? pct(m.precision) : '—'}</td><td>${pct(m.recall)}</td><td>${m.f1.toFixed(3)}</td></tr>`,
      )
      .join('')}</tbody></table></div></section>
    </div>
    <aside class="stack"><section class="card"><h2>실험 설계</h2><p>제품 등급과 센서값 다섯 가지를 사용했습니다. 번호와 고장 유형은 입력에서 제외했습니다.</p>
    ${['학습 6,000건', '검증 2,000건', '테스트 2,000건'].map((v, i) => `<div class="rule"></div><div class="flex between"><b>${v}</b><span>고장 ${r.positive_counts[i]}건</span></div>`).join('')}
    <div class="note">원본 UDI 순서로 나눴습니다. 검증 구간에서 재현율에 더 큰 가중치를 둔 F2가 가장 높은 기준을 골랐습니다.</div></section>
    <section class="card"><h2>미탐 사례</h2><p>이번 기준에서 놓친 고장 라벨의 UDI입니다. 번호를 선택하면 해당 센서값을 분석할 수 있습니다.</p>
    <div id="miss" class="actions spaced"></div></section>
    <section class="card"><h2>해석의 한계</h2><p>합성 데이터에서 현재 상태를 분류합니다. 미래 고장 시점이나 현장 성능을 보증하지 않습니다.</p>
    <p>모델 버전 <span class="num">${r.revision.slice(0, 12)}</span></p></section></aside>
    </div>`;
  // 슬라이더는 1~999 정수를 사용한다. 평가용으로는 1,000으로 나누고 사용자에게는 100점 단위로 환산한다.
  const paint = () => {
    const t = +$('#threshold').value / 1000;
    // 고장 라벨이 있지만 경보를 울리지 않은 행만 추려서 미탐 건수에서 해당 센서 입력으로 이동할 수 있게 한다.
    const missed = data.rows.filter((c) => c.score < t && c.target);
    const alerts = data.rows.filter((c) => c.score >= t);
    const tp = alerts.filter((c) => c.target).length,
      fp = alerts.length - tp,
      fn = missed.length;
    $('#th').textContent = (t * 100).toFixed(1);
    $('#matrix').innerHTML = [
      ['고장 탐지', tp, 'ok'],
      ['오탐 · 정상에 경보', fp, 'warn'],
      ['미탐 · 고장 놓침', fn, 'warn'],
      ['정상 판정', data.rows.length - fn - fp - tp, 'ok'],
    ]
      .map(([n, v, k]) => `<div class="${k}">${n}<b>${count(v)}건</b></div>`)
      .join('');
    $('#compare').textContent =
      `경보 ${alerts.length}건　 ·　 정밀도 ${alerts.length ? pct(tp / alerts.length) : '계산 불가'}　 ·　 재현율 ${pct(tp / (tp + fn))}`;
    $('#miss').innerHTML =
      missed.map((c) => `<button data-miss="${c.udi}">${c.udi}</button>`).join('') || '미탐 없음';
    $$('[data-miss]').forEach(
      (b) =>
        (b.onclick = () => {
          labSample = missed.find((c) => c.udi === +b.dataset.miss);
          location.hash = 'lab';
        }),
    );
  };
  $('#threshold').oninput = paint;
  $('#default').onclick = () => {
    $('#threshold').value = Math.round(r.boost.threshold * 1000);
    paint();
  };
  paint();
}

let labSample;
function verdict(item) {
  return `<span class="pill ${item.alert ? 'open' : 'closed'}">${item.alert ? '점검 대상' : '기준 미만'}</span>`;
}
// 단건 입력과 업로드는 같은 API 변환·검증 로직을 쓴다. 파일명이나 메모는 표시 전에 HTML로 변환하지 않는다.
function lab() {
  const c = labSample || data.cases[0];
  labSample = null;
  const fields = Object.keys(sensors);
  const limits = [
    [250, 400],
    [250, 450],
    [1, 10000],
    [0, 250],
    [0, 1000],
  ];
  root.innerHTML =
    title('센서 분석', '입력값은 이 PC에서 분석하며 점검 목록에 저장하지 않습니다.') +
    `<div class="layout"><section class="card"><div class="card-head"><h2>단건 분석</h2><small>초기값 UDI ${c.udi}</small></div>
    <form id="single"><div class="form"><label>제품 등급<select name="kind">${['L', 'M', 'H'].map((v) => `<option ${v === c.kind ? 'selected' : ''}>${v}</option>`).join('')}</select></label>
    ${fields.map((k, i) => `<label>${sensors[k][0]} (${sensors[k][1]})<input type="number" name="${k}" required min="${limits[i][0]}" max="${limits[i][1]}" step="${['rpm', 'wear'].includes(k) ? '1' : 'any'}" value="${c[k]}"></label>`).join('')}</div>
    <button class="primary full">입력값 분석</button></form></section>
    <aside class="card"><h2>분류 결과</h2><div id="result"></div><div class="rule"></div>
    <p>점수 ${score(data.report.boost.threshold)}점부터 점검 대상으로 표시합니다. 점수는 고장 확률이 아닙니다.</p>
    <div class="note">측정 단위를 먼저 확인하세요. 분석은 참고용이며 설비 제어 명령을 보내지 않습니다.</div></aside></div>
    <section class="card spaced"><div class="card-head"><h2>CSV 일괄 분석</h2>
    <a class="button" href="/static/sample.csv" download="sample.csv">${icon('download')}예제 CSV</a></div>
    <p>UTF-8 파일 · 최대 500행, 64 KiB · 열 순서 <span class="num">kind,air,process,rpm,torque,wear</span></p>
    <div class="drop"><label>센서 CSV 선택　<input id="csv" type="file" accept=".csv,text/csv"></label> <button id="sample">예제 4건 불러오기</button></div>
    <p class="spaced" id="batchStatus" role="status"></p><div id="batchTable" class="scroll"></div></section>`;
  // 조회 도중 입력이 달라지면 과거 센서값에 대한 답을 무시한다. 최신 요청만 표시하기 위한 일련번호다.
  let current = 0;
  const single = async () => {
    const ticket = ++current;
    const values = Object.fromEntries(new FormData($('#single')));
    fields.forEach((k) => (values[k] = +values[k]));
    try {
      const item = await api('score', values);
      if (ticket !== current || section !== 'lab') return;
      $('#result').innerHTML =
        `<div class="flex between spaced"><b class="big">${score(item.score)}<small> 점</small></b>${verdict(item)}</div>
       <p>${item.outside.length ? '학습 범위 밖 · ' + item.outside.map((k) => sensors[k][0]).join(', ') : '측정값이 모두 학습 범위 안에 있습니다.'}</p>`;
    } catch (err) {
      notify(err.message);
    }
  };
  $('#single').oninput = () => {
    current++;
    $('#result').textContent = '입력값을 바꿨습니다. 다시 분석하세요.';
  };
  $('#single').onsubmit = (e) => {
    e.preventDefault();
    single();
  };
  single();
  let batchTicket = 0;
  // 파일을 서버에 영구 저장하지 않는다. 파일 크기는 브라우저에서 먼저 확인하고 API에서 한 번 더 검증한다.
  async function batch(file) {
    const ticket = ++batchTicket;
    const status = $('#batchStatus'),
      holder = $('#batchTable');
    holder.innerHTML = '';
    status.textContent = '검사 중…';
    try {
      if (file.size > 65536) throw Error('파일은 64 KiB 이하만 가능합니다.');
      const rows = await api('batch', file, true);
      if (ticket !== batchTicket) return;
      status.textContent = `분석 ${rows.length}건 · 점검 대상 ${rows.filter((x) => x.alert).length}건 · 학습 범위 밖 ${rows.filter((x) => x.outside.length).length}건`;
      holder.innerHTML = `<table><thead><tr>${['순번', '등급', '공기 K', '공정 K', 'rpm', 'N·m', '분', '점수', '결과', '범위 밖'].map((x) => `<th>${x}</th>`).join('')}</tr></thead>
       <tbody>${rows.map((row, i) => `<tr><td>${i + 1}</td><td>${esc(row.kind)}</td>${fields.map((k) => `<td>${row[k]}</td>`).join('')}<td>${score(row.score)}</td><td>${verdict(row)}</td><td>${row.outside.map((k) => sensors[k][0]).join(', ') || '—'}</td></tr>`).join('')}</tbody></table>`;
    } catch (err) {
      if (ticket === batchTicket) status.textContent = err.message;
    }
  }
  $('#csv').onchange = (e) => {
    const file = e.target.files[0];
    if (file) batch(file);
  };
  $('#sample').onclick = async () => {
    try {
      $('#csv').value = '';
      const res = await fetch('/static/sample.csv');
      if (!res.ok) throw Error('예제 파일을 찾을 수 없습니다.');
      await batch(await res.blob());
    } catch (err) {
      notify(err.message);
    }
  };
}

// 해시를 경로로 사용해 브라우저 뒤로 가기와 새로고침을 지원한다. 서버는 세 화면에 같은 첫 문서를 제공한다.
function render() {
  if (!data) return;
  section = location.hash === '#lab' ? 'lab' : location.hash === '#model' ? 'model' : 'board';
  $$('nav a').forEach((a) => a.classList.toggle('current', a.hash === '#' + section));
  ({ board: drawBoard, model: validation, lab })[section]();
}
// 초기화와 강제 새로고침에서 사용하는 공통 경로다. 새로고침 실패 시 마지막으로 본 정보를 유지한다.
async function load(reloaded = false) {
  try {
    data = await api('overview');
    render();
    if (reloaded) notify('최신 점검 기록을 불러왔습니다.');
  } catch (err) {
    if (data) {
      notify(err.message);
      return;
    }
    root.innerHTML =
      '<div class="loading"><p>실행기 연결을 확인하세요.</p><button id="retry">다시 시도</button></div>';
    $('#retry').onclick = () => load();
  }
}
window.onhashchange = () => {
  window.scrollTo(0, 0);
  render();
};
load();
