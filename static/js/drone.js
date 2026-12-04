/*
  Пиксельный дрон на сцене «Мастерская у окна» (список задач, ноутбук от 1024 px).
  Дрон стоит на столе лягушонка; нажали на дрон — он взлетает, облетает лягушонка и садится обратно.

  В шаблоне:
    <canvas data-drone-canvas>  — прозрачный холст во весь экран позади окон страницы;
    <button data-drone-hit>     — невидимая кнопка поверх дрона (по ней и нажимают).

  Координаты маршрута — доли картинки сцены (workshop-wide.webp, 1672 × 941), а не экрана:
  картинка растянута «cover», поэтому дрон пересчитывается так же, как фон, и всегда стоит на столе.
*/
(function () {
  "use strict";

  /* Рисунок дрона 56 × 32 точки; phase (0–3) — положение лопастей. */
  function drawPixelDrone(ctx, phase) {
    var ink = "#222b2b";
    var metal = "#5b7977";
    var light = "#ede4b8";
    var amber = "#f1ae53";
    function rect(x, y, w, h, color) {
      ctx.fillStyle = color;
      ctx.fillRect(x, y, w, h);
    }
    function arm(x, y, direction) {
      for (var i = 0; i < 7; i++) {
        var left = x + direction * i * 2;
        var top = y + Math.floor(i * 0.85);
        rect(left, top, 4, 4, ink);
        rect(left + 1, top, 2, 1, metal);
      }
    }
    function motor(x, y, offset) {
      var blade = [8, 5, 2, 6][(phase + offset) % 4];
      rect(x - 2, y - 2, 5, 6, ink);
      rect(x - 1, y, 3, 2, amber);
      rect(x - blade, y - 4, blade, 2, ink);
      rect(x + 1, y - 5, blade, 2, ink);
      rect(x - blade, y - 4, Math.max(1, blade - 2), 1, light);
      rect(x + 2, y - 5, Math.max(1, blade - 2), 1, "#bcd6c8");
      rect(x - 1, y - 4, 3, 2, metal);
    }

    arm(12, 7, 1);
    arm(41, 7, -1);
    motor(12, 6, 0);
    motor(42, 6, 0);

    // Опоры и полозья.
    rect(20, 21, 3, 7, ink);
    rect(17, 27, 6, 2, ink);
    rect(33, 21, 3, 7, ink);
    rect(33, 27, 6, 2, ink);
    rect(17, 27, 5, 1, light);
    rect(34, 27, 4, 1, light);

    // Корпус, визор и два огонька.
    rect(19, 11, 17, 13, ink);
    rect(16, 14, 23, 7, ink);
    rect(21, 10, 12, 2, ink);
    rect(20, 12, 15, 2, light);
    rect(18, 14, 19, 4, amber);
    rect(20, 18, 15, 4, "#b98446");
    rect(22, 16, 12, 5, ink);
    rect(24, 17, 3, 2, "#acede4");
    rect(30, 17, 2, 2, "#acede4");
    rect(24, 22, 6, 3, ink);
    rect(26, 23, 2, 1, metal);

    for (var i = 0; i < 5; i++) {
      rect(7 + i * 2, 17 - Math.floor(i / 2), 4, 3, ink);
      rect(36 + i * 2, 15 + Math.floor(i / 2), 4, 3, ink);
    }
    motor(8, 18, 1);
    motor(47, 18, 1);
  }

  var canvas = document.querySelector("[data-drone-canvas]");
  var hit = document.querySelector("[data-drone-hit]");
  if (!canvas || !hit) return;

  var SCENE_W = 1672;
  var SCENE_H = 941;
  var DRONE_WIDTH = 0.055; // ширина дрона — доля ширины картинки (чуть больше катушки припоя)
  var duration = 4000;
  // Доля времени полёта, затем x и y низа полозьев — доли картинки сцены.
  // Старт и посадка — на столе между тисками и коробочкой с микросхемой.
  var route = [
    [0, .165, .73], [.12, .165, .73], [.32, .22, .48], [.55, .42, .25],
    [.68, .46, .26], [.80, .33, .40], [.96, .165, .73], [1, .165, .73]
  ];

  var ctx = canvas.getContext("2d");
  var sprite = document.createElement("canvas");
  sprite.width = 56;
  sprite.height = 32;
  var pixels = sprite.getContext("2d");
  var reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)");
  var request = 0;
  var flying = false;
  var lastElapsed = duration;

  // Где на экране картинка сцены (фон растянут «cover» и стоит по центру).
  function sceneBox() {
    var w = window.innerWidth;
    var h = window.innerHeight;
    var k = Math.max(w / SCENE_W, h / SCENE_H);
    return {w: SCENE_W * k, h: SCENE_H * k, left: (w - SCENE_W * k) / 2, top: (h - SCENE_H * k) / 2};
  }

  function resize() {
    var dpr = window.devicePixelRatio || 1;
    canvas.width = Math.round(window.innerWidth * dpr);
    canvas.height = Math.round(window.innerHeight * dpr);
    paint(lastElapsed);
  }

  function paint(elapsed) {
    lastElapsed = elapsed;
    var dpr = window.devicePixelRatio || 1;
    var box = sceneBox();
    var t = reducedMotion.matches ? 1 : Math.min(1, elapsed / duration);
    var end = route.findIndex(function (point, index) { return index > 0 && point[0] >= t; });
    var a = route[end - 1];
    var b = route[end];
    var u = (t - a[0]) / (b[0] - a[0]);
    var smooth = u * u * (3 - 2 * u);
    var x = box.left + (a[1] + (b[1] - a[1]) * smooth) * box.w;
    var y = box.top + (a[2] + (b[2] - a[2]) * smooth) * box.h;
    var floor = box.top + route[0][2] * box.h;
    var height = Math.max(0, (floor - y) / box.h);
    var scale = DRONE_WIDTH * box.w / 56;
    var angle = t > .12 && t < .96 ? Math.sin(t * Math.PI * 2) * Math.PI / 45 : 0;
    var phase = t > .03 && t < .98 ? Math.floor(elapsed / 65) % 4 : 0;

    pixels.clearRect(0, 0, 56, 32);
    drawPixelDrone(pixels, phase);
    ctx.setTransform(1, 0, 0, 1, 0, 0);
    ctx.clearRect(0, 0, canvas.width, canvas.height);
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    // Тень на столе: чем выше дрон, тем она меньше и бледнее.
    var shadowAlpha = Math.max(0, .45 - height * .65);
    var shadowWidth = Math.max(0, 21 - height * 26) * scale;
    if (shadowAlpha > 0 && shadowWidth > 0) {
      ctx.fillStyle = "rgba(42,35,27," + shadowAlpha + ")";
      ctx.beginPath();
      ctx.ellipse(x, floor, shadowWidth, 2 * scale, 0, 0, 2 * Math.PI);
      ctx.fill();
    }
    ctx.save();
    ctx.translate(x, y);
    ctx.rotate(angle);
    ctx.scale(scale, scale);
    ctx.imageSmoothingEnabled = false;
    ctx.drawImage(sprite, -28, -29);
    ctx.restore();

    // Невидимая кнопка — там, где сейчас дрон.
    hit.style.left = (x - 28 * scale) + "px";
    hit.style.top = (y - 29 * scale) + "px";
    hit.style.width = (56 * scale) + "px";
    hit.style.height = (32 * scale) + "px";
  }

  function launch() {
    if (flying || reducedMotion.matches) return;
    flying = true;
    var start = performance.now();
    function tick(now) {
      var elapsed = now - start;
      paint(elapsed);
      if (elapsed < duration) {
        request = window.requestAnimationFrame(tick);
      } else {
        flying = false;
      }
    }
    window.cancelAnimationFrame(request);
    tick(start);
  }

  hit.addEventListener("click", launch);
  window.addEventListener("resize", resize);
  resize();
})();
