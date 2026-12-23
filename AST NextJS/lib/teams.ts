/** lib/teams.ts — workspaces, members and invitations, as the backend describes them (AST 2.0/auth/workspaces.py). */
export type Role = "owner" | "editor" | "viewer";

export interface WorkspaceEntry {
  id: string;
  name: string;
  kind: "personal" | "team";
  role: Role;
}

export interface InvitationToMe {
  id: string;
  team: string;
  role: Role;
  invitedBy: string;
  expiresAt: string;
}

export interface MyWorkspaces {
  success: boolean;
  workspaces: WorkspaceEntry[];
  invitations: InvitationToMe[];
}

export interface TeamMember {
  id: string;
  email: string;
  role: Role;
  since: string;
  you: boolean;
}

export interface OpenWorkspace {
  success: boolean;
  error?: string;
  name: string;
  kind: "personal" | "team";
  role: Role;
  members: TeamMember[];
  invitations: { id: string; email: string; role: Role; expiresAt: string }[]; // empty for everybody but an owner
}

export interface TeamAnswer {
  success: boolean;
  id?: string | null; // of the team that was made or joined
  error?: string;
}

export const ROLES: { role: Role; label: string; may: string }[] = [
  { role: "viewer", label: "Viewer", may: "opens everything, changes nothing" },
  { role: "editor", label: "Editor", may: "also adds, cleans and asks, and deletes what they added" },
  { role: "owner", label: "Owner", may: "also deletes everything and manages the members" },
];

/** What an owner or a member can do to a team, each a path of the backend: /workspace/<change>. */
export const TEAM_CHANGES = ["rename", "invite", "withdraw", "role", "remove"] as const;
export type TeamChange = (typeof TEAM_CHANGES)[number];

/** What deleting the open team removes, and later whether it is done. */
export interface TeamDeletion {
  success: boolean;
  name?: string;
  goes?: string[];
  members?: string[]; // who else loses it, as a sentence
  finished?: boolean; // false: some files are still in use and are removed later
  error?: string;
}
