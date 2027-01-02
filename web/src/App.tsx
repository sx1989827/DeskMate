import './App.css'
import {Button} from "./components/ui/button.tsx";
import {io} from 'socket.io-client';
import {MicCapture} from './interview/capture';
import {PcmPlayer} from './interview/player';
import {useEffect, useRef, useState} from "react";
import Markdown from "react-markdown";
import remarkGfm from "remark-gfm";
import rehypeRaw from "rehype-raw";
import rehypeSanitize from "rehype-sanitize";
import {ProfileForm} from "./ProfileForm.tsx";
import {emptyProfile, type Profile} from "./profile.ts";
import {isIOS, ScreenKeeper} from "./interview/device.ts";
type Phase = 'idle' | 'preparing' | 'interviewing' | 'evaluating' | 'done';
// In development the page comes from Vite (5173) and the socket from the voice server (5002).
// Built with `run.py --prod`, the voice server serves the page itself, so the socket is same-origin.
const SOCKET_URL = import.meta.env.VITE_SOCKET_URL ?? (import.meta.env.DEV ? 'http://127.0.0.1:5002' : window.location.origin);
const socket = io(SOCKET_URL, {transports: ['websocket'], autoConnect: false});
const mic = new MicCapture();
const player = new PcmPlayer(24000, 0.3);
const screenKeeper = new ScreenKeeper();
const IOS = isIOS();
const inInterview = () => phase === 'preparing' || phase === 'interviewing';
let phase: Phase = 'idle' as Phase;
let micOpen = true;
const ECHO_TAIL_MS = 200;
mic.onFrame = (pcm) => {
    if ((phase !== 'interviewing' && phase!=="preparing") || !micOpen || !socket.connected) return;
    socket.emit('audio_in', pcm); // Python 端收到的是 bytes
};
let reopenTimer: ReturnType<typeof setTimeout> | undefined;

function closeMic() {
    clearTimeout(reopenTimer); // 等待开麦期间又来了新音频：取消开麦
    micOpen = false;
}

function App() {
    const logEl = useRef<HTMLDivElement>(null)
    const statusEl = useRef<HTMLSpanElement>(null)
    const [sarahWH,setSarahWH] = useState("w-40 h-40")
    const [mikeWH,setMikeWH] = useState("w-40 h-40")
    const [btnValue, setBtnValue] = useState("Start interview")
    const [evaluation,setEvaluation]=useState("")
    const [uiPhase, setUiPhase] = useState<Phase>('idle')
    const [profile, setProfile] = useState<Profile>(emptyProfile)
    const [profileMsg, setProfileMsg] = useState("")
    const [saving, setSaving] = useState(false)
    const [paused, setPaused] = useState(false)
    async function shutdown() {
        setPaused(false);
        await screenKeeper.release();
        await mic.stop(); // 释放麦克风；下一场面试需要重新"检查麦克风"
        await player.close();
        if (phase === 'done') setPhase('done', statusEl.current!.textContent ?? 'Done'); // 刷新按钮状态
    }
    function setPhase(p: Phase, text?: string) {
        phase = p;
        setUiPhase(p);
        statusEl.current!.textContent = text ?? p;
        const between = p === 'idle' || p === 'done';
        setBtnValue(between ? 'Start interview' : 'End interview');
    }

    function appendLog(who: 'You' | 'Interviewer', text: string) {
        if (!text.trim()) return;
        const line = document.createElement('div');
        line.className = who === 'You' ? 'you' : 'them';
        line.textContent = `${who}: ${text}`;
        logEl.current!.appendChild(line);
        logEl.current!.scrollTop = logEl.current!.scrollHeight;
    }

    async function saveProfile(): Promise<boolean> {
        if (!socket.connected) {
            setProfileMsg("Not connected to the server.");
            return false;
        }
        setSaving(true);
        try {
            const res = await socket.timeout(10000).emitWithAck('save_profile', profile) as
                { ok: boolean; error?: string; profile?: Profile };
            if (!res.ok) {
                setProfileMsg(res.error ?? "Could not save.");
                return false;
            }
            if (res.profile) setProfile(res.profile);
            setProfileMsg("Saved.");
            return true;
        } catch {
            setProfileMsg("The server did not answer.");
            return false;
        } finally {
            setSaving(false);
        }
    }

    /** After the phone locked its screen or the app was switched, the browser has stopped the microphone.
     *  A tap is needed to start it (and playback) again. */
    async function continueInterview() {
        try {
            await mic.stop();
            await mic.start();
            await player.resume();
            if (IOS) await player.kick();
            await screenKeeper.acquire();
            micOpen = true;
            setPaused(false);
        } catch (err) {
            statusEl.current!.textContent = `Microphone error: ${(err as Error).message}`;
        }
    }

    async function startInterview() {
        if (phase !== 'idle' && phase !== 'done') return;
        if (!(await saveProfile())) return;
        player.init();
        try {
            await mic.start();
        } catch (err) {
            statusEl.current!.textContent = `Microphone error: ${(err as Error).message}`;
            await player.close();
            return;
        }
        if (IOS) await player.kick();
        await screenKeeper.acquire();
        logEl.current!.textContent = '';
        setEvaluation("");
        socket.emit('start_interview');
        player.beep();
        setPhase('preparing', 'Preparing your interview…');
        void player.startAmbience()
    }

    useEffect(() => {
        mic.onInterrupted = () => {
            if (inInterview()) setPaused(true);
        };
        document.addEventListener('visibilitychange', () => {
            if (document.visibilityState !== 'visible' || !inInterview()) return;
            void screenKeeper.acquire();              // the browser dropped it while hidden
            if (!mic.isAlive()) setPaused(true);
        });

        // Deployed with a login: a closed session shows up as a refused socket; go to the login page.
        socket.on('connect_error', async () => {
            if (import.meta.env.DEV) return;
            try {
                const r = await fetch('/auth/check', {credentials: 'same-origin'});
                if (r.status === 401) window.location.href = '/login';
            } catch {
                // server unreachable: socket.io keeps retrying
            }
        });

        socket.on('connect', async () => {
            try {
                const p = await socket.timeout(10000).emitWithAck('get_profile') as Profile;
                setProfile(p);
            } catch {
                setProfileMsg("Could not load your saved profile.");
            }
        });
        socket.connect();

        socket.on('plan_progress', ({msg}: { msg: string }) => {
            if (phase === 'preparing') statusEl.current!.textContent = `Preparing your interview… ${msg}`;
        });

        socket.on('plan_error', (e: { msg: string } | string) => {
            void screenKeeper.release();
            const msg = typeof e === 'string' ? e : e.msg;
            setPhase('idle', msg);
            player.stopAmbience();
            void shutdown();
        });

        socket.on('audio_out', (msg: { utt: string; data: ArrayBuffer,speaker:string }) => {
            closeMic();
            player.enqueue(msg.utt, msg.data);
            if(msg.speaker.toLocaleLowerCase()=="sarah") {
                setSarahWH("w-50 h-50")
            } else if(msg.speaker.toLocaleLowerCase()=="mike") {
                setMikeWH("w-50 h-50")
            }
        });
        socket.on('utterance_end', async ({utt}: { utt: string }) => {
            await player.whenDrained();
            socket.emit('playback_done', {utt});
            clearTimeout(reopenTimer);
            reopenTimer = setTimeout(() => (micOpen = true), ECHO_TAIL_MS);
            setSarahWH("w-40 h-40")
            setMikeWH("w-40 h-40")
        });

        socket.on('flush', ({utt}: { utt?: string }) => {
            player.flush(utt);
            clearTimeout(reopenTimer);
            micOpen = true;
        });

        socket.on('plan_ready', () => setPhase('interviewing', 'Interviewing'));

        socket.on('transcript', (t: { input: string; output: string }) => {
            appendLog('You', t.input);
            appendLog('Interviewer', t.output);
        });

        socket.on('session_closed', () => {
            if (phase === 'idle') return; // the interview never started (plan error)
            setPaused(false);
            void screenKeeper.release();
            setPhase('evaluating', 'Evaluating…')
            player.stopAmbience()
        });

        socket.on('evaluation', (e: { data: string }) => {
            setEvaluation(e.data);
            setPhase('evaluating', 'Evaluating…');
        });

        socket.on("done",()=>{
            setPhase('done', "Done");
            void shutdown();
        })

        socket.on('disconnect', () => {
            if (phase !== 'done') setPhase('idle', 'Disconnected');
        });

    }, [])
    return (
        <div className={"flex flex-col md:flex-row"}>
            <div className={"flex items-center md:h-dvh flex-col gap-5 w-full md:w-3/4 overflow-auto py-8 px-4 md:px-6"}>
                <div className={"flex w-full justify-center items-center gap-5"}>
                    <div className={`${sarahWH} max-w-[40vw] max-h-[40vw] flex justify-center items-center bg-gray-600 text-white`}>Sarah</div>
                    <div className={`${mikeWH} max-w-[40vw] max-h-[40vw] flex justify-center items-center bg-gray-600 text-white`}>Mike</div>
                </div>
                <Button onClick={startInterview} className={"bg-blue-500"}
                        disabled={uiPhase !== 'idle' && uiPhase !== 'done'}>Start interview</Button>
                <span ref={statusEl} className={"text-center"}></span>
                {paused && (
                    <div className={"flex flex-col items-center gap-2 rounded border border-amber-300 bg-amber-50 p-3 text-center text-sm"}>
                        <span>The microphone stopped because the screen was locked or the browser was left.</span>
                        <Button onClick={() => void continueInterview()} className={"bg-blue-500"}>Continue interview</Button>
                    </div>
                )}
                {IOS && (uiPhase === 'preparing' || uiPhase === 'interviewing') && !paused && (
                    <span className={"text-center text-xs text-gray-500"}>
                        On iPhone, wear headphones: while the microphone is on, iOS plays the interviewers through the quiet earpiece.
                        Keep this page open; locking the screen stops the microphone.
                    </span>
                )}
                {!import.meta.env.DEV && (uiPhase === 'idle' || uiPhase === 'done') && (
                    <a href="/logout" className={"text-xs text-gray-500 underline"}>Log out</a>
                )}
                {(uiPhase === 'idle' || uiPhase === 'done') && (
                    <ProfileForm profile={profile} onChange={setProfile} onSave={() => void saveProfile()}
                                 saving={saving} message={profileMsg}/>
                )}
            </div>
            <div className={"flex md:h-dvh flex-col gap-5 w-full md:w-1/4 overflow-auto px-4 md:px-0 pb-8"}>
                <div ref={logEl} className={"mb-5"}></div>
                <div className="
                    prose
                    prose-sm
                    prose-neutral
                    dark:prose-invert
                    max-w-none
                    min-w-0
                    wrap-anywhere
                ">
                    <Markdown
                        remarkPlugins={[remarkGfm]}
                        rehypePlugins={[rehypeRaw, rehypeSanitize]}
                    >
                        {evaluation}
                    </Markdown>
                </div>
            </div>
        </div>

    )
}

export default App
