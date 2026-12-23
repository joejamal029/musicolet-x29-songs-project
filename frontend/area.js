// Mark the area to read on a real screenshot. The image never leaves the browser.
(() => {
    const $ = (id) => document.getElementById(id);
    const dialog = $('areaDialog'), canvas = $('areaCanvas'), ctx = canvas.getContext('2d');
    let image = null, box = null, start = null;   // box: [left, top, right, bottom] in image pixels

    const percent = () => [box[0] / image.width, box[1] / image.height, box[2] / image.width, box[3] / image.height]
        .map(v => Math.round(v * 1000) / 10);
    const usable = () => image && box && box[2] - box[0] >= 10 && box[3] - box[1] >= 10;

    function draw() {
        if (!image) return;
        ctx.drawImage(image, 0, 0);
        if (box) {
            const [l, t, r, b] = box;
            ctx.fillStyle = 'rgba(0, 0, 0, 0.55)';
            ctx.fillRect(0, 0, image.width, t);
            ctx.fillRect(0, b, image.width, image.height - b);
            ctx.fillRect(0, t, l, b - t);
            ctx.fillRect(r, t, image.width - r, b - t);
            ctx.strokeStyle = '#38bdf8';
            ctx.lineWidth = Math.max(2, image.width / 250);
            ctx.strokeRect(l, t, r - l, b - t);
        }
        const ok = usable(), pct = ok ? percent() : null;
        for (let i = 0; i < 4; i++) {
            dialog.querySelector(`[data-px="${i}"]`).textContent = ok ? box[i] : '–';
            dialog.querySelector(`[data-pct="${i}"]`).textContent = ok ? `${pct[i]}%` : '–';
        }
        $('areaSize').textContent = ok
            ? `${box[2] - box[0]} × ${box[3] - box[1]} of ${image.width} × ${image.height} px` : '–';
        $('areaRegion').value = ok ? `--region ${pct.join(',')}` : '';
        $('areaUse').disabled = $('areaCopy').disabled = !ok;
    }

    function point(e) {
        const r = canvas.getBoundingClientRect();
        const clamp = (v, max) => Math.round(Math.min(Math.max(v, 0), max));
        return [clamp((e.clientX - r.left) * image.width / r.width, image.width),
                clamp((e.clientY - r.top) * image.height / r.height, image.height)];
    }

    canvas.addEventListener('pointerdown', (e) => {
        start = point(e);
        canvas.setPointerCapture(e.pointerId);
    });
    canvas.addEventListener('pointermove', (e) => {
        if (!start) return;
        const [x, y] = point(e);
        box = [Math.min(start[0], x), Math.min(start[1], y), Math.max(start[0], x), Math.max(start[1], y)];
        draw();
    });
    ['pointerup', 'pointercancel'].forEach(n => canvas.addEventListener(n, () => { start = null; }));

    $('areaFile').addEventListener('change', async (e) => {
        if (!e.target.files[0]) return;
        try {
            image = await createImageBitmap(e.target.files[0]);
        } catch {
            alert("That file couldn't be opened as an image.");
            return;
        }
        canvas.width = image.width;
        canvas.height = image.height;
        canvas.classList.remove('hidden');
        const saved = savedArea();   // start from the last marked area
        box = saved && saved.map((v, i) => Math.round(v / 100 * (i % 2 ? image.height : image.width)));
        draw();
    });

    $('areaCopy').addEventListener('click', async () => {
        try {
            await navigator.clipboard.writeText($('areaRegion').value);
            $('areaCopy').textContent = 'Copied';
            setTimeout(() => { $('areaCopy').textContent = 'Copy'; }, 1500);
        } catch {
            $('areaRegion').select();
        }
    });

    $('areaUse').addEventListener('click', () => {
        localStorage.setItem('markedArea', JSON.stringify(percent()));
        ['cropL', 'cropT', 'cropR', 'cropB'].forEach((id, i) => { $(id).value = box[i]; });
        const mode = $('cropModeSelect');
        mode.value = 'percent';
        mode.dispatchEvent(new Event('change'));
        dialog.close();
    });
    $('areaClose').addEventListener('click', () => dialog.close());
    $('markAreaBtn').addEventListener('click', () => dialog.showModal());

    if (savedArea()) $('cropModeSelect').value = 'percent';
})();
