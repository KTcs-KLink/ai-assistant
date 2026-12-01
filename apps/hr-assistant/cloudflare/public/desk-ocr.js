let library;

function tesseract() {
  if (!library) {
    library = new Promise((resolve, reject) => {
      const script = document.createElement("script");
      script.src = "/ocr/tesseract.min.js";
      script.onload = () => resolve(window.Tesseract);
      script.onerror = () => { library = undefined; reject(new Error("사진 판독 도구를 불러오지 못했어요.")); };
      document.head.append(script);
    });
  }
  return library;
}

export function validatePhoto(file) {
  if (!file || !/\.(?:png|jpe?g|bmp)$/i.test(file.name) || file.size === 0 || file.size > 5 * 1024 * 1024) {
    throw new Error("5MB 이내의 PNG, JPEG, BMP 사진을 첨부해 주세요.");
  }
}

function needsReview(result) {
  // Korean OCR can confuse the short vowel strokes in 초 and 조, even in sharper photos.
  const mixedUnits = /(?:시간|소요|지연).{0,32}\d+\s*(?:조(?:원)?\s*에서.{0,15}\d+\s*(?:초|분|시간)|(?:초|분|시간)\s*에서.{0,15}\d+\s*조(?:원)?)\s*(?:로|으로)/u;
  return result.confidence < 65 || mixedUnits.test(result.text);
}

async function recognize(api, file, progress, detailed = false) {
  const worker = await api.createWorker(["kor", "eng"], 1, {
    workerPath: "/ocr/worker.min.js",
    corePath: "/ocr/core",
    langPath: detailed ? "/ocr/lang/detailed" : "/ocr/lang",
    cachePath: detailed ? "klink-ocr-v2" : "klink-ocr-compact-v1",
    workerBlobURL: false,
    logger(message) {
      if (message.status === "recognizing text") progress(Math.round(message.progress * 100));
    },
  });
  try {
    await worker.setParameters({ tessedit_pageseg_mode: api.PSM.SINGLE_COLUMN });
    let { data } = await worker.recognize(file);
    if (needsReview(data)) {
      const photo = await createImageBitmap(file);
      try {
        const scale = Math.min(1.5, 4000 / Math.max(photo.width, photo.height));
        const canvas = document.createElement("canvas");
        canvas.width = Math.max(1, Math.round(photo.width * scale));
        canvas.height = Math.max(1, Math.round(photo.height * scale));
        canvas.getContext("2d").drawImage(photo, 0, 0, canvas.width, canvas.height);
        await worker.setParameters({ tessedit_pageseg_mode: api.PSM.SINGLE_BLOCK });
        const revised = (await worker.recognize(canvas)).data;
        if (!needsReview(revised) && revised.text.trim() && revised.text.length >= data.text.length * 0.8) data = revised;
      } finally {
        photo.close();
      }
    }
    return data;
  } finally {
    await worker.terminate();
  }
}

export async function readPhoto(file, progress) {
  validatePhoto(file);
  const api = await tesseract();
  let data = await recognize(api, file, progress);
  if (needsReview(data) && data.text.trim()) {
    const detailed = await recognize(api, file, progress, true).catch(() => null);
    if (detailed && !needsReview(detailed) && detailed.text.length >= data.text.length * 0.8) data = detailed;
  }
  const text = data.text.trim();
  if (!text) throw new Error("사진에서 읽을 글자를 찾지 못했어요. 더 선명한 사진을 보내 주세요.");
  return { text, needsReview: needsReview(data) };
}
