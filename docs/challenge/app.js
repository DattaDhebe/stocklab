'use strict';

const get = id => document.getElementById(id);
const spanish = document.documentElement.lang === 'es';
const net = group => group.returns.at(-1);
const percent = value => spanish ? value.toFixed(2).replace('.', ',') + ' %' : value.toFixed(2) + '%';
const winRate = group => group.wins * 100 / group.trades;
const returnLabel = group => (net(group) > 0 ? '+' : '') + percent(net(group));

const rounds = spanish ? [
  {
    title: 'Con un coste del 0,20 %, ¿qué grupo obtuvo mayor rentabilidad neta?',
    choices: ['Todas las acciones elegibles', 'Las tres primeras', 'Los dos grupos empataron'],
    answer: '1',
    hint: 'Elige el 0,20 % y compara la columna de rentabilidad neta. Sigue cada línea hasta el final.',
    explain: 'Las tres primeras lograron un ' + returnLabel(replays[20].picks) + ' frente al ' + returnLabel(replays[20].watch_pool) + ' del grupo completo.'
  },
  {
    title: 'Duplica el coste al 0,40 %. De las 96 operaciones de las tres primeras, ¿cuántas siguieron dando beneficios?',
    answer: String(replays[40].picks.wins),
    hint: 'Elige el 0,40 %. Busca el primer número de la columna «Éxitos / operaciones» en la fila «Primeras tres».',
    explain: 'Las operaciones rentables bajaron de ' + replays[20].picks.wins + ' a ' + replays[40].picks.wins + '. Se evaluaron las mismas 96 operaciones.'
  },
  {
    title: '¿Qué ocurrió con las tres primeras al aplicar cualquiera de los dos costes?',
    choices: [
      'Lograron una mayor tasa de éxito y una mayor rentabilidad neta.',
      'Su rentabilidad neta fue menor a pesar de una mayor tasa de éxito.',
      'Su rentabilidad neta fue mayor a pesar de una menor tasa de éxito.'
    ],
    answer: '2',
    hint: 'Alterna entre ambos costes. Compara primero los porcentajes de éxito y después las rentabilidades netas.',
    explain: 'Con un coste del 0,40 %, las tres primeras ganaron en el ' + percent(winRate(replays[40].picks)) + ' de las operaciones frente al ' + percent(winRate(replays[40].watch_pool)) + ' del grupo completo, pero lograron mayor rentabilidad.'
  }
] : [
  {
    title: 'At 0.20% cost, which group finished with the higher net return?',
    choices: ['The full pool', 'The top three', 'Both finished level'],
    answer: '1',
    hint: 'Select 0.20% and compare the Net return column. Follow each line to its last point.',
    explain: 'The top three returned ' + returnLabel(replays[20].picks) + ' versus ' + returnLabel(replays[20].watch_pool) + ' for the full pool.'
  },
  {
    title: 'Double the cost to 0.40%. How many of the 96 top-three trades still made a profit?',
    answer: String(replays[40].picks.wins),
    hint: 'Set the chart to 0.40%. Read the first number under Wins / trades for the top three.',
    explain: 'Profitable trades fell from ' + replays[20].picks.wins + ' to ' + replays[40].picks.wins + '. Both runs used the same 96 trades.'
  },
  {
    title: 'Which statement about the top three holds at both costs?',
    choices: [
      'They had a higher win rate and a higher net return.',
      'They had a lower net return despite a higher win rate.',
      'They had a higher net return despite a lower win rate.'
    ],
    answer: '2',
    hint: 'Toggle between the costs. Compare the win rates as percentages, then compare net returns separately.',
    explain: 'At 0.40%, the top three won ' + percent(winRate(replays[40].picks)) + ' of trades versus ' + percent(winRate(replays[40].watch_pool)) + ' for the pool, yet finished ahead.'
  }
];

let cost = 20;
let step = 0;
let checked = false;

function drawChart() {
  const chart = get('chart');
  const w = chart.clientWidth, h = chart.clientHeight;
  if (w < 100 || h < 80) return;
  const x = index => 42 + (w - 50) * index / 50;
  const y = value => 8 + (15 - value) * (h - 36) / 23;
  const run = replays[cost];
  let svg = '<g fill="#c1dad4" font-size="11.5" font-family="system-ui,sans-serif">';
  for (const level of [-5, 0, 5, 10, 15]) {
    svg += `<text x="34" y="${y(level)+4}" text-anchor="end">${level}%</text>
      <path d="M42 ${y(level)} H${w-8}" stroke="#c1dad4" opacity="${level === 0 ? 0.6 : 0.18}"/>`;
  }
  const dates = spanish ? ['15 ene', '9 jul', '31 dic'] : ['15 Jan', '9 Jul', '31 Dec'];
  for (const [i, label] of dates.entries()) {
    const index = i * 25;
    const anchor = index === 0 ? 'start' : index === 50 ? 'end' : 'middle';
    svg += `<text x="${x(index)}" y="${h-3}" text-anchor="${anchor}">${label}</text>`;
  }
  for (const [group, color, dash] of [[run.picks, '#78efc4', 'none'], [run.watch_pool, '#ffd582', '5 5']]) {
    const points = group.returns.map((value, i) => x(i) + ',' + y(value)).join(' ');
    svg += `<polyline points="${points}" stroke="${color}" stroke-width="2.8" stroke-dasharray="${dash}" fill="none" stroke-linejoin="round"/>
      <circle cx="${x(50)}" cy="${y(net(group))}" r="4" fill="${color}"/>`;
  }
  chart.innerHTML = svg + '</g>';
}

function updateReplay() {
  cost = Number(document.querySelector('input[name="cost"]:checked').value);
  const {picks, watch_pool: pool} = replays[cost];
  const values = [picks, pool].flatMap(group => [
    returnLabel(group), percent(winRate(group)), group.wins + ' / ' + group.trades
  ]);
  document.querySelectorAll('tbody td').forEach((cell, i) => cell.textContent = values[i]);
  get('summary').textContent = spanish
    ? `Coste del ${percent(cost / 100)}. Ambos grupos empezaron con una caída y terminaron en positivo. Las tres primeras ${values[0]}, todas ${values[3]}.`
    : `Cost ${percent(cost / 100)}. Both groups fell early and finished positive. Top three ${values[0]}, full pool ${values[3]}.`;
  drawChart();
}

function showRound() {
  checked = false;
  const round = rounds[step];
  get('step').textContent = spanish
    ? (round ? 'Pregunta ' + (step + 1) + ' de 3' : '3 de 3 resueltas')
    : (round ? 'Question ' + (step + 1) + ' of 3' : '3 of 3 solved');
  document.querySelectorAll('.track i').forEach((bar, i) => {
    bar.className = i < step ? 'done' : i === step ? 'active' : '';
  });
  get('feedback').textContent = '';
  get('question').textContent = round?.title ?? (spanish ? 'Reto completado' : 'Challenge complete');
  get('check').textContent = round
    ? (spanish ? 'Comprobar respuesta' : 'Check answer')
    : (spanish ? 'Volver a jugar' : 'Play again');
  get('result').hidden = Boolean(round);
  get('share-status').textContent = '';
  get('share-text').hidden = true;
  if (!round) {
    get('answers').textContent = spanish
      ? 'Las tres primeras superaron al grupo completo con ambos costes. La tasa de éxito mide la proporción de operaciones rentables. La rentabilidad neta también depende del tamaño de las ganancias y pérdidas, del peso de cada posición y del efectivo sin invertir. Estos resultados solo se aplican a esta simulación.'
      : 'The top three finished ahead of the full pool at both costs. Win rate counts profitable trades. Net return also depends on the size of wins and losses, position weights and cash left idle. These results apply only to the fictional sample.';
    showCard();
  } else if (round.choices) {
    get('answers').innerHTML = '<div role="radiogroup" aria-labelledby="question">' +
      round.choices.map((text, i) => `<label class="choice"><input type="radio" name="answer" value="${i}">${text}</label>`).join('') +
      '</div>';
  } else {
    const label = spanish ? 'Número de operaciones rentables' : 'Number of profitable trades';
    const range = spanish ? '0 a 96' : '0 to 96';
    get('answers').innerHTML = `<label>${label}<input type="text" inputmode="numeric" name="answer" autocomplete="off" placeholder="${range}"></label>`;
  }
}

function reset() {
  step = 0;
  document.querySelector('input[value="20"]').checked = true;
  updateReplay();
  showRound();
  get('chart-title').setAttribute('tabindex', '-1');
  get('chart-title').focus();
}

function submit(event) {
  event.preventDefault();
  if (step === rounds.length) return reset();
  if (checked) {
    step++;
    showRound();
    get('question').focus();
    return;
  }
  const round = rounds[step];
  const status = get('feedback');
  status.className = '';
  const value = new FormData(event.currentTarget).get('answer')?.trim();
  if (!value) {
    status.textContent = spanish
      ? (round.choices ? 'Elige una respuesta para continuar.' : 'Introduce el número de operaciones.')
      : (round.choices ? 'Choose one answer to continue.' : 'Enter a number of trades.');
    return;
  }
  if (!round.choices && (!/^\d+$/.test(value) || Number(value) > 96)) {
    status.textContent = spanish ? 'Introduce un número entero del 0 al 96.' : 'Enter a whole number from 0 to 96.';
    return;
  }
  if ((round.choices ? value : String(Number(value))) !== round.answer) {
    status.textContent = (spanish ? 'Inténtalo de nuevo. ' : 'Try again. ') + round.hint;
    return;
  }
  checked = true;
  document.querySelectorAll('#answers input').forEach(input => input.disabled = true);
  status.className = 'success';
  status.textContent = (spanish ? '¡Correcto! ' : 'Correct. ') + round.explain;
  get('check').textContent = step === rounds.length - 1
    ? (spanish ? 'Ver resultados' : 'See results')
    : (spanish ? 'Siguiente pregunta →' : 'Next question →');
  get('check').focus();
}

async function copyText(text, status) {
  try {
    await navigator.clipboard.writeText(text.textContent);
    status.textContent = spanish ? 'Texto copiado.' : 'Copied.';
  } catch {
    text.hidden = false;
    text.focus();
    const selection = window.getSelection();
    selection.selectAllChildren(text);
    status.textContent = spanish ? 'Elige Copiar en el menú del navegador.' : 'Select Copy from your browser menu.';
  }
}

get('challenge').hidden = false;
document.querySelectorAll('input[name="cost"]').forEach(input => input.addEventListener('change', updateReplay));
document.querySelector('form').addEventListener('submit', submit);
get('reset').addEventListener('click', reset);
get('copy').addEventListener('click', () => copyText(get('prompt'), get('copied')));
get('share').addEventListener('click', () => copyText(get('share-text'), get('share-status')));
get('download').addEventListener('click', saveCard);
new ResizeObserver(drawChart).observe(get('chart'));
updateReplay();
showRound();
