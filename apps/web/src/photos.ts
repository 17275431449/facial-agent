export interface LocalPhoto { file: File; url: string }
export function validateFiles(files: File[], existing: number): void {
  if (existing + files.length > 3) throw new Error('每次最多使用 3 张照片，请移除多余照片。');
  for (const file of files) {
    if (!['image/jpeg', 'image/png'].includes(file.type)) throw new Error('请选择静态 JPG 或 PNG 照片。');
    if (!file.size || file.size > 5 * 1024 * 1024) throw new Error('单张照片不能为空或超过 5 MB。');
  }
}
export async function preparePhoto(file: File): Promise<LocalPhoto> {
  const url = URL.createObjectURL(file);
  try {
    await new Promise<void>((resolve, reject) => {
      const image = new Image();
      image.onload = () => {
        if (image.naturalWidth * image.naturalHeight > 20_000_000) reject(new Error('单张照片不得超过 2000 万像素。'));
        else if (Math.min(image.naturalWidth, image.naturalHeight) < 480) reject(new Error('照片边长至少为 480 像素。'));
        else resolve();
      };
      image.onerror = () => reject(new Error('照片无法打开，请重新选择。'));
      image.src = url;
    });
    return { file, url };
  } catch (error) { URL.revokeObjectURL(url); throw error; }
}
export function downloadText(text: string, name: string, type = 'text/markdown;charset=utf-8'): void {
  const url = URL.createObjectURL(new Blob([text], { type }));
  const anchor = document.createElement('a'); anchor.href = url; anchor.download = name; anchor.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
