import { expect, it } from 'vitest';
import { validateFiles } from './photos';
it('enforces the current three-photo limit and blocks empty or unsupported uploads', () => {
  const image = new File(['a'], 'image.png', { type: 'image/png' });
  expect(() => validateFiles([image, image], 2)).toThrow('最多使用 3 张');
  expect(() => validateFiles([new File([], 'empty.png', { type: 'image/png' })], 0)).toThrow('不能为空');
  expect(() => validateFiles([new File(['x'], 'image.svg', { type: 'image/svg+xml' })], 0)).toThrow('静态 JPG');
  expect(() => validateFiles([image], 2)).not.toThrow();
});
