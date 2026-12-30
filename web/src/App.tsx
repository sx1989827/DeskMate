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
type Phase = 'idle' | 'preparing' | 'interviewing' | 'evaluating' | 'done';
const socket = io('http://127.0.0.1:5002',{transports: ['websocket'], autoConnect: false});
const mic = new MicCapture();
const player = new PcmPlayer(24000, 0.3);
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
    async function shutdown() {
        await mic.stop(); // 释放麦克风；下一场面试需要重新"检查麦克风"
        await player.close();
        if (phase === 'done') setPhase('done', statusEl.current!.textContent ?? 'Done'); // 刷新按钮状态
    }
    function setPhase(p: Phase, text?: string) {
        phase = p;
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

    async function startInterview() {
        player.init();
        try {
            await mic.start();
        } catch (err) {
            statusEl.current!.textContent = `Microphone error: ${(err as Error).message}`;
            await player.close();
            return;
        }
        logEl.current!.textContent = '';
        setEvaluation("");
        socket.connect();
        socket.emit('start_interview'); // 连接建立前 emit 的消息会被缓存，连上后再发出
        player.beep();
        setPhase('preparing', 'Preparing your interview…');
        void player.startAmbience()
    }

    useEffect(() => {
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
        <div className={"flex"}>
            <div className={"flex justify-center items-center h-dvh flex-col gap-5 w-3/4"}>
                <div className={"flex w-full justify-center items-center gap-5"}>
                    <div className={`${sarahWH} flex justify-center items-center bg-gray-600 text-white`}>Sarah</div>
                    <div className={`${mikeWH} flex justify-center items-center bg-gray-600 text-white`}>Mike</div>
                </div>
                <Button onClick={startInterview} className={"bg-blue-500"}>Start interview</Button>
                <span ref={statusEl}></span>
            </div>
            <div className={"flex h-dvh flex-col gap-5 w-1/4 overflow-auto"}>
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
