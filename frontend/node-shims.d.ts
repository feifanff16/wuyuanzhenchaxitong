declare const __dirname: string

declare module 'path' {
  export function resolve(...paths: string[]): string
}
