'use strict';

// Both lines show the same fictional top-three strategy at different costs.
function showCard() {
  const url = 'https://dattadhebe.github.io/stocklab/' + (spanish ? 'es/' : '');
  const low = returnLabel(replays[20].picks);
  const high = returnLabel(replays[40].picks);
  const result = spanish
    ? `Completé el reto de StockLab (3/3). En esta simulación ficticia, al duplicar el coste del 0,20 % al 0,40 %, la rentabilidad neta de las tres primeras acciones bajó del ${low} al ${high}.`
    : `I solved the StockLab challenge (3/3). In this fictional replay, doubling costs from 0.20% to 0.40% cut the top three’s net return from ${low} to ${high}.`;
  get('share-text').textContent = result + ' ' + url;
  const canvas = get('card');
  canvas.setAttribute('aria-label', result);
  const ctx = canvas.getContext('2d');
  if (!ctx) return; // The text and link are still available.
  const mint = '#78efc4', gold = '#ffd582', paper = '#f5fff9';
  const label = (text, x, y, size, color, weight = 600, align = 'left', maxWidth = 1080) => {
    ctx.fillStyle = color;
    ctx.font = `${weight} ${size}px Arial, "Liberation Sans", sans-serif`;
    ctx.textAlign = align;
    ctx.fillText(text, x, y, maxWidth);
  };

  ctx.fillStyle = '#0a302c';
  ctx.fillRect(0, 0, canvas.width, canvas.height);
  ctx.fillStyle = mint;
  [23, 15, 36].forEach((height, i) => ctx.fillRect(60 + i * 15, 89 - height, 9, height));
  label('StockLab', 117, 89, 45, paper, 700);
  label(spanish ? 'RETO COMPLETADO   3/3' : 'CHALLENGE COMPLETE   3/3', 1140, 86, 30, mint, 700, 'right');
  label(spanish ? '¿Qué pasa si duplicas el coste?' : 'What if trading costs double?', 58, 190, 62, paper, 700);
  label(spanish ? 'Rentabilidad neta de las tres primeras' : 'Net return of the top three', 60, 247, 33, '#c1dad4');

  // A common scale keeps the two return paths directly comparable.
  const x = i => 60 + i * 12;
  const y = value => 435 - 10 * value;
  ctx.fillStyle = '#34605a';
  for (const level of [-5, 0, 5, 10, 15]) ctx.fillRect(60, y(level), 613, level === 0 ? 3 : 1);
  for (const [cost, color, baseline] of [[20, mint, 344], [40, gold, 456]]) {
    const series = replays[cost].picks;
    ctx.strokeStyle = color;
    ctx.lineWidth = 6;
    ctx.lineJoin = 'round';
    ctx.setLineDash(cost === 20 ? [] : [14, 8]);
    ctx.beginPath();
    series.returns.forEach((value, index) => ctx.lineTo(x(index), y(value)));
    ctx.stroke();
    ctx.beginPath();
    ctx.arc(x(series.returns.length - 1), y(net(series)), 9, 0, 2 * Math.PI);
    ctx.fillStyle = color;
    ctx.fill();
    label((spanish ? 'Coste ' : 'Cost ') + percent(cost / 100), 716, baseline, 29, paper, 600, 'left', 179);
    label(returnLabel(series), 1140, baseline + 5, 50, color, 700, 'right', 222);
  }
  ctx.fillStyle = '#34605a';
  ctx.fillRect(60, 531, 1080, 2);
  label(spanish ? 'Simulación ficticia · 2025' : 'Fictional replay · 2025', 60, 591, 29, '#c1dad4', 600, 'left', 450);
  label(url.replace('https://', ''), 1140, 591, 29, paper, 600, 'right', 596);
  canvas.hidden = false;
  get('download').hidden = false;
}

function saveCard() {
  const link = document.createElement('a');
  link.download = spanish ? 'stocklab-reto.png' : 'stocklab-challenge.png';
  link.href = get('card').toDataURL('image/png');
  link.click();
}
