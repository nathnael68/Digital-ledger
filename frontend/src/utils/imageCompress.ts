/**
 * Resizes and compresses large mobile camera photos (e.g., 12MP iPhone shots)
 * client-side before upload so uploads finish in < 1s and stay well within
 * Render free-tier memory limits without losing OCR text clarity.
 * PDFs and already-small images are returned untouched.
 */
export async function compressImageForUpload(
  file: File,
  maxDimension: number = 1600,
  jpegQuality: number = 0.85
): Promise<File> {
  // Never alter PDFs or non-image files
  if (!file.type || !file.type.startsWith('image/')) {
    return file;
  }
  // Skip tiny images (< 300 KB)
  if (file.size < 300 * 1024) {
    return file;
  }
  // In non-browser test environments (e.g. JSDOM), skip canvas compression gracefully
  if (typeof document === 'undefined' || typeof createImageBitmap === 'undefined') {
    return file;
  }

  try {
    const bitmap = await createImageBitmap(file);
    let targetW = bitmap.width;
    let targetH = bitmap.height;

    if (Math.max(targetW, targetH) > maxDimension) {
      const scale = maxDimension / Math.max(targetW, targetH);
      targetW = Math.round(targetW * scale);
      targetH = Math.round(targetH * scale);
    }

    const canvas = document.createElement('canvas');
    canvas.width = targetW;
    canvas.height = targetH;
    const ctx = canvas.getContext('2d');
    if (!ctx) {
      bitmap.close();
      return file;
    }

    ctx.fillStyle = '#FFFFFF';
    ctx.fillRect(0, 0, targetW, targetH);
    ctx.drawImage(bitmap, 0, 0, targetW, targetH);
    bitmap.close();

    const compressedBlob: Blob | null = await new Promise((resolve) =>
      canvas.toBlob((blob) => resolve(blob), 'image/jpeg', jpegQuality)
    );

    if (!compressedBlob || compressedBlob.size >= file.size) {
      return file;
    }

    const baseName = file.name.replace(/\.[^.]+$/, '') || 'scan';
    return new File([compressedBlob], `${baseName}.jpg`, {
      type: 'image/jpeg',
      lastModified: Date.now(),
    });
  } catch {
    // Fallback safely to original file if browser cannot decode bitmap
    return file;
  }
}
