import {Button} from "./components/ui/button.tsx";
import type {Profile, Repo} from "./profile.ts";

type Props = {
    profile: Profile;
    onChange: (p: Profile) => void;
    onSave: () => void;
    saving: boolean;
    message: string;
};

const field = "w-full rounded border border-gray-300 p-2 text-sm";

export function ProfileForm({profile, onChange, onSave, saving, message}: Props) {
    const setRepo = (i: number, patch: Partial<Repo>) =>
        onChange({...profile, repos: profile.repos.map((r, j) => (j === i ? {...r, ...patch} : r))});
    const removeRepo = (i: number) =>
        onChange({...profile, repos: profile.repos.filter((_, j) => j !== i)});
    const addRepo = () =>
        onChange({...profile, repos: [...profile.repos, {url: "", name: "", enabled: true}]});

    return (
        <div className="flex w-full max-w-3xl flex-col gap-3 text-left">
            <label className="flex flex-col gap-1 text-sm font-medium">
                Resume
                <textarea className={`${field} h-32`} value={profile.resume}
                          placeholder="Paste your resume as plain text"
                          onChange={e => onChange({...profile, resume: e.target.value})}/>
            </label>
            <label className="flex flex-col gap-1 text-sm font-medium">
                Job description
                <textarea className={`${field} h-32`} value={profile.jd}
                          placeholder="Paste the job description"
                          onChange={e => onChange({...profile, jd: e.target.value})}/>
            </label>
            <div className="flex flex-col gap-2">
                <div className="text-sm font-medium">
                    Projects <span className="font-normal text-gray-500">(public GitHub repositories; tick the ones to talk about this time)</span>
                </div>
                {profile.repos.map((r, i) => (
                    <div key={i} className="flex items-center gap-2">
                        <input type="checkbox" checked={r.enabled} title="Use in this interview"
                               onChange={e => setRepo(i, {enabled: e.target.checked})}/>
                        <input className={`${field} w-40`} value={r.name} placeholder="Name on your resume"
                               onChange={e => setRepo(i, {name: e.target.value})}/>
                        <input className={field} value={r.url} placeholder="https://github.com/owner/repo"
                               onChange={e => setRepo(i, {url: e.target.value})}/>
                        <button className="px-2 text-gray-500 hover:text-red-600" title="Remove"
                                onClick={() => removeRepo(i)}>✕
                        </button>
                    </div>
                ))}
                <div>
                    <Button variant="outline" onClick={addRepo}>Add project</Button>
                </div>
            </div>
            <div className="flex items-center gap-3">
                <Button variant="outline" onClick={onSave} disabled={saving}>{saving ? "Saving…" : "Save"}</Button>
                <span className="text-sm text-gray-600">{message}</span>
            </div>
        </div>
    );
}
