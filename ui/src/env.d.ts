declare const __APP_VERSION__: string

/** Valve Oil UI's messages, split by scripts/messages-plugin.ts. */
declare module 'virtual:vo-messages' {
  type Part = () => Promise<{ default: Record<string, string> }>
  /** The first page's English messages, by key. */
  export const first: Record<string, string>
  /** Each language's other parts, its first page (English's is `first`) and the rest. */
  export const loaders: Record<string, { first?: Part; rest: Part }>
}
