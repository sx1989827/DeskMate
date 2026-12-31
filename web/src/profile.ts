export type Repo = { url: string; name: string; enabled: boolean };
export type Profile = { resume: string; jd: string; repos: Repo[] };

export const emptyProfile: Profile = {resume: "", jd: "", repos: []};
