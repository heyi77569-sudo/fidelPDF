/**
 * Client-side handoff store: transfers a dropped PDF File from the Home Page or
 * any SEO Scenario Page directly into /app without losing File binary or forcing login.
 */
export interface PendingUploadPayload {
  file: File;
  dstLang: string;
  preset: string;
  translateImages: boolean;
  sourceSlug?: string;
}

let pendingUpload: PendingUploadPayload | null = null;

export function setPendingUpload(payload: PendingUploadPayload): void {
  pendingUpload = payload;
}

export function consumePendingUpload(): PendingUploadPayload | null {
  const item = pendingUpload;
  pendingUpload = null;
  return item;
}
