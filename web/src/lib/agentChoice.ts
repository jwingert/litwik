/* What the chat pane offers for a Claude agent: the models its Claude Code lists (with their effort levels and whether
   auto mode is open to them), and what a message then sends. */

import type { AgentInfo, ChatMode, ModelChoice } from '../agentApi';

export const EFFORT_LABEL: Record<string, string> = { low: 'Low', medium: 'Medium', high: 'High', xhigh: 'Extra high', max: 'Max' };

/** The models to offer: Claude Code's own list when the service read it, else the agent's plain names. */
export function modelChoices(agent: Pick<AgentInfo, 'models' | 'choices'> | undefined): ModelChoice[] {
  if (!agent) return [];
  if (agent.choices?.length) return agent.choices;
  return agent.models.map((m) => ({ value: m, label: m || 'Default model', about: '', efforts: [], auto: false, more: false }));
}

/** The chosen model's entry; the default ('') when it is not listed. */
export function chosenModel(agent: Pick<AgentInfo, 'models' | 'choices'> | undefined, model: string): ModelChoice | undefined {
  const all = modelChoices(agent);
  return all.find((c) => c.value === model) ?? all.find((c) => c.value === '');
}

/** The effort a message sends: the chosen one when the model has it, else '' (the model's own default). */
export function sentEffort(choice: ModelChoice | undefined, effort: string): string {
  return choice && choice.efforts.includes(effort) ? effort : '';
}

/** Whether auto mode can be chosen for this model (Claude Code says so per model; a plain list says nothing: no). */
export function autoOpen(agent: Pick<AgentInfo, 'full'> | undefined, choice: ModelChoice | undefined): boolean {
  return agent?.full === true && choice?.auto === true;
}

/** The pane offers two ways of working, both with every tool: 'auto' (Claude Code's auto mode decides each action,
    the default) and 'full' (Manual: it asks you before each change, command and read outside the wiki's folders).
    The choice kept from before: 'full' stays Manual; anything else ('read' and 'edit' are no longer offered) is Auto. */
export function keptMode(stored: unknown): 'auto' | 'full' {
  return stored === 'full' ? 'full' : 'auto';
}

/** The mode a message is sent with. A lab server wiki's chat reads, or edits the member's open document when the agent
    may make changes and read was not chosen (the server's wiki stays read-only); a setup run is a setup run; full tools and auto mode
    are Claude's own (another agent may make changes and no more); auto falls back to full tools on a model without it. */
export function sentMode(
  wanted: ChatMode,
  agent: Pick<AgentInfo, 'edits' | 'full'>,
  choice: ModelChoice | undefined,
  remote: boolean,
  setup: boolean,
): ChatMode {
  if (remote) return setup || !agent.edits || wanted === 'read' ? 'read' : 'edit';
  if (setup) return 'setup';
  if (!agent.edits) return 'read';
  if ((wanted === 'full' || wanted === 'auto') && !agent.full) return 'edit';
  if (wanted === 'auto' && !autoOpen(agent, choice)) return 'full';
  return wanted;
}
