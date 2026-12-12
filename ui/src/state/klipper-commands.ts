// Klipper knows several hundred commands, and many selectors ask about one on every store change; each list Klipper
// reports gets a set once. No import-time side effects, so box-model and tests can use it.
const commandSets = new WeakMap<readonly string[], Set<string>>()

/** Whether `commands` (PrinterState.commands, upper case) holds a G-code command. */
export function hasCommand(commands: readonly string[], name: string) {
  let set = commandSets.get(commands)
  if (!set) commandSets.set(commands, (set = new Set(commands)))
  return set.has(name.toUpperCase())
}
