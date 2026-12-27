'use strict';

const get = id => document.getElementById(id);
const net = group => group.returns.at(-1);
const percent = value => value.toFixed(2) + '%';
const winRate = group => group.wins * 100 / group.trades;
const returnLabel = group => (net(group) > 0 ? '+' : '') + percent(net(group));

const rounds = [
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
  for (const [index, label] of [[0, '15 Jan'], [25, '9 Jul'], [50, '31 Dec']]) {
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
  get('summary').textContent = `Cost ${percent(cost / 100)}. Both groups fell early and finished positive. Top three ${values[0]}, full pool ${values[3]}.`;
  drawChart();
}

function showRound() {
  checked = false;
  const round = rounds[step];
  get('step').textContent = round ? 'Question ' + (step + 1) + ' of 3' : '3 of 3 solved';
  document.querySelectorAll('.track i').forEach((bar, i) => {
    bar.className = i < step ? 'done' : i === step ? 'active' : '';
  });
  get('feedback').textContent = '';
  get('question').textContent = round?.title ?? 'Challenge complete';
  get('check').textContent = round ? 'Check answer' : 'Play again';
  if (!round) {
    get('answers').textContent = 'The top three finished ahead of the full pool at both costs. Win rate counts profitable trades. Net return also depends on the size of wins and losses, position weights and cash left idle. These results apply only to the fictional sample.';
  } else if (round.choices) {
    get('answers').innerHTML = '<div role="radiogroup" aria-labelledby="question">' +
      round.choices.map((text, i) => `<label class="choice"><input type="radio" name="answer" value="${i}">${text}</label>`).join('') +
      '</div>';
  } else {
    get('answers').innerHTML = '<label>Number of profitable trades<input type="text" inputmode="numeric" name="answer" autocomplete="off" placeholder="0 to 96"></label>';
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
    status.textContent = round.choices ? 'Choose one answer to continue.' : 'Enter a number of trades.';
    return;
  }
  if (!round.choices && (!/^\d+$/.test(value) || Number(value) > 96)) {
    status.textContent = 'Enter a whole number from 0 to 96.';
    return;
  }
  if ((round.choices ? value : String(Number(value))) !== round.answer) {
    status.textContent = 'Try again. ' + round.hint;
    return;
  }
  checked = true;
  document.querySelectorAll('#answers input').forEach(input => input.disabled = true);
  status.className = 'success';
  status.textContent = 'Correct. ' + round.explain;
  get('check').textContent = step === rounds.length - 1 ? 'See results' : 'Next question →';
  get('check').focus();
}

async function copyPrompt() {
  const text = get('prompt');
  try {
    await navigator.clipboard.writeText(text.textContent);
    get('copied').textContent = 'Copied.';
  } catch {
    const selection = window.getSelection();
    selection.selectAllChildren(text);
    get('copied').textContent = 'Select Copy from your browser menu.';
  }
}

get('challenge').hidden = false;
document.querySelectorAll('input[name="cost"]').forEach(input => input.addEventListener('change', updateReplay));
document.querySelector('form').addEventListener('submit', submit);
get('reset').addEventListener('click', reset);
get('copy').addEventListener('click', copyPrompt);
new ResizeObserver(drawChart).observe(get('chart'));
updateReplay();
showRound();
