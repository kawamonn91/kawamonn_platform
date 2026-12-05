import { BadRequestException, ConflictException } from '@nestjs/common';
import { isReservedAccountName } from './reserved-names';

/**
 * account_name は、ホスト上の利用者フォルダ名（SSH_BASE 配下）と
 * SSH コンテナ名・プロビジョニング用スクリプトの引数に使われる。
 *
 * そのため、パスの区切りや特別な意味を持つ名前・純数値 UID 誤認を招く名前を通してはいけない。
 *   - "." や ".." はフォルダの外を指す
 *   - "." で始まる名前は隠しフォルダになり、同期の対象から外れる
 *   - "-" で始まる名前は、スクリプトに渡したときにオプションとして解釈されうる
 *   - 数字のみ（例: "0"）は Docker/OCI で数値 UID（root 等）として解釈されうる
 * 先頭は英字、2文字目以降は英数字と _ . - だけ、全体で 32 文字までにする。
 */
export const ACCOUNT_NAME_PATTERN = /^[a-zA-Z][a-zA-Z0-9_.-]{0,31}$/;

export const ACCOUNT_NAME_RULE_MESSAGE =
  'Username must start with a letter, contain only letters, numbers, _ . -, and be at most 32 characters';

export function isValidAccountName(name: unknown): name is string {
  return typeof name === 'string' && ACCOUNT_NAME_PATTERN.test(name);
}

/** 新規作成・登録時に利用者名として割り当て可能か検査する(規則外は 400、予約語は 409) */
export function assertAssignableAccountName(name: string): void {
  if (!isValidAccountName(name)) {
    throw new BadRequestException(ACCOUNT_NAME_RULE_MESSAGE);
  }
  if (isReservedAccountName(name)) {
    throw new ConflictException(
      'This account name is reserved and cannot be used.',
    );
  }
}

/** メールアドレスの正規化(前後の空白除去と小文字化) */
export function normalizeEmail(email: string): string {
  return email.trim().toLowerCase();
}
