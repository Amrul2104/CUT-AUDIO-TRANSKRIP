import os
import subprocess
import re
import threading
import time
import tkinter as tk
from tkinter import ttk, filedialog, messagebox

# ================== CONFIG ==================
DEFAULT_SILENCE_DB = -35
DEFAULT_MIN_SILENCE = 0.4
FFMPEG_BIN = "ffmpeg"
FFPROBE_BIN = "ffprobe"

VIDEO_EXT = (".mp4", ".mov", ".avi", ".mkv", ".webm", ".flv", ".wmv", ".mpeg", ".mpg")
AUDIO_EXT = (".mp3", ".wav", ".aac", ".m4a", ".flac", ".ogg", ".opus", ".wma", ".alac", ".aiff", ".amr")

# ================== COLORS ==================
BG = "#0d1117"
FRAME_BG = "#161b22"
ACCENT = "#58a6ff"
GREEN = "#3fb950"
RED = "#f85149"
ORANGE = "#d29922"
TEXT = "#c9d1d9"
TEXT_MUTED = "#8b949e"
BTN_BG = "#238636"
BTN_HOVER = "#2ea043"
INPUT_BG = "#0d1117"

# ================== CORE ==================
def cmd_run(cmd):
    return subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True).stderr

def detect_silence(media, db, min_dur, progress_callback=None):
    """Detect silence segments using ffmpeg silencedetect filter."""
    cmd = [
        FFMPEG_BIN, "-i", media,
        "-af", f"silencedetect=noise={db}dB:d={min_dur}",
        "-f", "null", "-"
    ]
    log = cmd_run(cmd)

    starts, ends = [], []
    for line in log.splitlines():
        if "silence_start" in line:
            m = re.search(r"silence_start: ([\d.eE+-]+)", line)
            if m:
                starts.append(float(m.group(1)))
        elif "silence_end" in line:
            m = re.search(r"silence_end: ([\d.eE+-]+)", line)
            if m:
                ends.append(float(m.group(1)))

    # Pair unmatched starts/ends
    if len(ends) < len(starts):
        ends.extend([None] * (len(starts) - len(ends)))

    return starts, ends

def get_duration(media):
    out = subprocess.check_output([
        FFPROBE_BIN, "-v", "error",
        "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1", media
    ]).decode().strip()
    return float(out)

def build_segments(duration, silence_starts, silence_ends):
    """Build active (non-silent) segments from silence data."""
    active = []
    last_end = 0.0

    for s, e in zip(silence_starts, silence_ends):
        if e is None:
            e = duration
        if s > last_end + 0.1:
            active.append((last_end, s))
        last_end = e

    if last_end < duration - 0.1:
        active.append((last_end, duration))

    return active

def is_audio_file(filepath):
    return os.path.splitext(filepath)[1].lower() in AUDIO_EXT

def fmt_time(sec):
    m, s = divmod(int(sec), 60)
    return f"{m:02d}:{s:02d}"

def process_file(input_file, output_path, db, min_silence, progress_callback=None):
    """Full pipeline: detect silence -> build segments -> cut -> concat."""
    is_audio = is_audio_file(input_file)
    ext = os.path.splitext(input_file)[1].lower()

    if progress_callback:
        progress_callback("detect", 10)

    silence_starts, silence_ends = detect_silence(input_file, db, min_silence)
    duration = get_duration(input_file)
    segments = build_segments(duration, silence_starts, silence_ends)

    if not segments:
        raise Exception("Tidak ada segmen aktif terdeteksi. File mungkin penuh keheningan.")

    if progress_callback:
        progress_callback("segments", 30, len(segments))

    import tempfile
    with tempfile.TemporaryDirectory() as tmpdir:
        concat_list = os.path.join(tmpdir, "list.txt")

        for i, (start, end) in enumerate(segments):
            part = os.path.join(tmpdir, f"part_{i:04d}{ext}")
            if is_audio:
                cmd = [FFMPEG_BIN, "-y", "-ss", str(start), "-to", str(end),
                       "-i", input_file, "-c:a", "copy", "-avoid_negative_ts", "make_zero", part]
            else:
                cmd = [FFMPEG_BIN, "-y", "-ss", str(start), "-to", str(end),
                       "-i", input_file,
                       "-c:v", "libx264", "-preset", "ultrafast", "-crf", "23",
                       "-c:a", "aac", "-b:a", "128k",
                       "-avoid_negative_ts", "make_zero", part]
            subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

            if progress_callback:
                progress_callback("cut", 30 + int((i + 1) / len(segments) * 40), i + 1, len(segments))

            with open(concat_list, "a") as f:
                f.write(f"file '{part}'\n")

        if is_audio:
            merge_cmd = [FFMPEG_BIN, "-y", "-f", "concat", "-safe", "0",
                         "-i", concat_list, "-c", "copy", output_path]
        else:
            merge_cmd = [FFMPEG_BIN, "-y", "-f", "concat", "-safe", "0",
                         "-i", concat_list, "-c:v", "libx264", "-preset", "ultrafast",
                         "-c:a", "aac", "-b:a", "128k", output_path]

        if progress_callback:
            progress_callback("merge", 80)

        subprocess.run(merge_cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

        if progress_callback:
            progress_callback("done", 100)

# ================== GUI ==================
class SilenceCutterApp:
    def __init__(self, root):
        self.root = root
        root.title("Silence Cutter")
        root.geometry("720x720")
        root.configure(bg=BG)
        root.resizable(True, True)

        self.files = []
        self.output_dir = ""
        self.db_var = tk.DoubleVar(value=DEFAULT_SILENCE_DB)
        self.min_dur_var = tk.DoubleVar(value=DEFAULT_MIN_SILENCE)
        self.output_name_var = tk.StringVar(value="silence_cut_result")
        self.processing = False

        self._build_ui()

    def _build_ui(self):
        pad = {"padx": 15, "pady": 5}

        # === HEADER ===
        header = tk.Frame(self.root, bg=BG)
        header.pack(fill="x", pady=(15, 0))
        tk.Label(header, text="Cut Silence", font=("Segoe UI", 22, "bold"),
                 bg=BG, fg=ACCENT).pack(side=tk.LEFT, padx=pad["padx"])
        tk.Label(header, text="Auto-potong bagian diam/senyap dari video & audio",
                 font=("Segoe UI", 9), bg=BG, fg=TEXT_MUTED).pack(side=tk.LEFT, padx=(0, 10))

        # === FILE LIST ===
        file_frame = tk.LabelFrame(self.root, text=" Files", font=("Segoe UI", 10, "bold"),
                                    bg=FRAME_BG, fg=ACCENT, bd=1, relief=tk.FLAT)
        file_frame.pack(fill="both", expand=True, **pad)

        btn_row = tk.Frame(file_frame, bg=FRAME_BG)
        btn_row.pack(fill="x", padx=8, pady=4)
        tk.Button(btn_row, text=" Add Files", font=("Segoe UI", 9), bg=ACCENT, fg=BG, bd=0,
                  padx=12, pady=4, command=self.add_files).pack(side=tk.LEFT, padx=3)
        tk.Button(btn_row, text=" Add Folder", font=("Segoe UI", 9), bg=ACCENT, fg=BG, bd=0,
                  padx=12, pady=4, command=self.add_folder).pack(side=tk.LEFT, padx=3)
        tk.Button(btn_row, text=" Remove", font=("Segoe UI", 9), bg=RED, fg="white", bd=0,
                  padx=12, pady=4, command=self.remove_selected).pack(side=tk.LEFT, padx=3)
        tk.Button(btn_row, text=" Clear All", font=("Segoe UI", 9), bg=ORANGE, fg=BG, bd=0,
                  padx=12, pady=4, command=self.clear_all).pack(side=tk.LEFT, padx=3)

        self.listbox = tk.Listbox(file_frame, selectmode=tk.EXTENDED, bg=INPUT_BG, fg=TEXT,
                                  font=("Consolas", 10), relief=tk.FLAT,
                                  selectbackground="#1f6feb", selectforeground="white",
                                  activestyle="none")
        self.listbox.pack(fill="both", expand=True, padx=8, pady=4)

        self.file_count_label = tk.Label(file_frame, text="0 file", bg=FRAME_BG, fg=TEXT_MUTED, font=("Segoe UI", 8))
        self.file_count_label.pack(anchor="w", padx=10, pady=(0, 4))

        # === SETTINGS ===
        set_frame = tk.LabelFrame(self.root, text=" Settings", font=("Segoe UI", 10, "bold"),
                                   bg=FRAME_BG, fg=ACCENT, bd=1, relief=tk.FLAT)
        set_frame.pack(fill="x", **pad)

        # Silence threshold
        s1 = tk.Frame(set_frame, bg=FRAME_BG)
        s1.pack(fill="x", padx=10, pady=5)
        tk.Label(s1, text="Silence Threshold (dB):", font=("Segoe UI", 9),
                 bg=FRAME_BG, fg=TEXT).pack(side=tk.LEFT)
        db_slider = ttk.Scale(s1, from_=-60, to=-10, orient=tk.HORIZONTAL, variable=self.db_var)
        db_slider.pack(side=tk.LEFT, fill="x", expand=True, padx=(10, 5))
        self.db_label = tk.Label(s1, text="-35 dB", font=("Consolas", 9), bg=FRAME_BG, fg=ACCENT)
        self.db_label.pack(side=tk.LEFT)
        db_slider.configure(command=self._on_db_change)

        # Min silence duration
        s2 = tk.Frame(set_frame, bg=FRAME_BG)
        s2.pack(fill="x", padx=10, pady=3)
        tk.Label(s2, text="Min Silence Duration (sec):", font=("Segoe UI", 9),
                 bg=FRAME_BG, fg=TEXT).pack(side=tk.LEFT)
        sd_slider = ttk.Scale(s2, from_=0.1, to=3.0, orient=tk.HORIZONTAL, variable=self.min_dur_var)
        sd_slider.pack(side=tk.LEFT, fill="x", expand=True, padx=(10, 5))
        self.sd_label = tk.Label(s2, text="0.4s", font=("Consolas", 9), bg=FRAME_BG, fg=ACCENT)
        self.sd_label.pack(side=tk.LEFT)
        sd_slider.configure(command=self._on_sd_change)

        # === OUTPUT ===
        out_frame = tk.LabelFrame(self.root, text=" Output", font=("Segoe UI", 10, "bold"),
                                   bg=FRAME_BG, fg=ACCENT, bd=1, relief=tk.FLAT)
        out_frame.pack(fill="x", **pad)

        o1 = tk.Frame(out_frame, bg=FRAME_BG)
        o1.pack(fill="x", padx=10, pady=5)
        tk.Label(o1, text="Folder:", font=("Segoe UI", 9), bg=FRAME_BG, fg=TEXT).pack(side=tk.LEFT)
        tk.Button(o1, text=" Browse...", font=("Segoe UI", 8), bg=ACCENT, fg=BG, bd=0,
                  padx=10, pady=3, command=self.pick_folder).pack(side=tk.LEFT, padx=10)
        self.folder_label = tk.Label(o1, text="Belum dipilih", font=("Segoe UI", 9),
                                      bg=FRAME_BG, fg=TEXT_MUTED, wraplength=400)
        self.folder_label.pack(side=tk.LEFT, fill="x", expand=True)

        o2 = tk.Frame(out_frame, bg=FRAME_BG)
        o2.pack(fill="x", padx=10, pady=(0, 5))
        tk.Label(o2, text="Filename:", font=("Segoe UI", 9), bg=FRAME_BG, fg=TEXT).pack(side=tk.LEFT)
        self.name_entry = ttk.Entry(o2, textvariable=self.output_name_var, font=("Consolas", 9),
                                     width=30)
        self.name_entry.pack(side=tk.LEFT, padx=10)

        # === PROGRESS ===
        prog_frame = tk.Frame(self.root, bg=BG)
        prog_frame.pack(fill="x", **pad)

        self.progress_bar = ttk.Progressbar(prog_frame, orient="horizontal", mode="determinate")
        self.progress_bar.pack(fill="x", pady=(0, 3))

        self.status_label = tk.Label(prog_frame, text="Ready  Select files and click Start.",
                                      font=("Segoe UI", 9), bg=BG, fg=TEXT_MUTED)
        self.status_label.pack()

        # === START BUTTON ===
        self.start_btn = tk.Button(self.root, text=" START PROCESSING",
                                    font=("Segoe UI", 13, "bold"), bg=BTN_BG, fg="white",
                                    bd=0, padx=20, pady=12, command=self.start)
        self.start_btn.pack(fill="x", padx=15, pady=8)

    def _on_db_change(self, val):
        self.db_label.config(text=f"{float(val):.0f} dB")

    def _on_sd_change(self, val):
        self.sd_label.config(text=f"{float(val):.1f}s")

    # --- File management ---
    VALID_EXT = VIDEO_EXT + AUDIO_EXT

    def add_files(self):
        files = filedialog.askopenfilenames(
            title="Pilih file video/audio",
            filetypes=[("Media Files", f"*{' *'.join(self.VALID_EXT)}"), ("All Files", "*.*")]
        )
        self._add_files(files)

    def add_folder(self):
        folder = filedialog.askdirectory(title="Pilih folder berisi media")
        if folder:
            files = []
            for f in sorted(os.listdir(folder)):
                full = os.path.join(folder, f)
                if os.path.isfile(full) and os.path.splitext(f)[1].lower() in self.VALID_EXT:
                    files.append(full)
            self._add_files(files)

    def _add_files(self, files):
        count = 0
        for f in files:
            if f not in self.files:
                self.files.append(f)
                self.listbox.insert("end", os.path.basename(f))
                count += 1
        if count:
            self._update_count()

    def remove_selected(self):
        selected = sorted(self.listbox.curselection(), reverse=True)
        for i in selected:
            self.listbox.delete(i)
            self.files.pop(i)
        self._update_count()

    def clear_all(self):
        self.listbox.delete(0, "end")
        self.files.clear()
        self._update_count()

    def _update_count(self):
        n = len(self.files)
        self.file_count_label.config(text=f"{n} file")

    def pick_folder(self):
        folder = filedialog.askdirectory()
        if folder:
            self.output_dir = folder
            self.folder_label.config(text=folder, fg=GREEN)

    # --- Processing ---
    def set_status(self, text, color=None):
        self.status_label.config(text=text)
        if color:
            self.status_label.config(fg=color)

    def set_progress(self, pct):
        self.progress_bar["value"] = pct

    def start(self):
        if not self.files:
            messagebox.showerror("Error", "Belum ada file ditambahkan.")
            return
        if not self.output_dir:
            messagebox.showerror("Error", "Folder output belum dipilih.")
            return

        self.start_btn.config(state="disabled")
        self.set_progress(0)

        params = {
            "files": list(self.files),
            "output_dir": self.output_dir,
            "base_name": self.output_name_var.get().strip() or "result",
            "db": self.db_var.get(),
            "min_dur": self.min_dur_var.get(),
        }

        threading.Thread(target=self._run_workers, args=(params,), daemon=True).start()

    def _progress_handler(self, event, pct, *extras):
        if event == "detect":
            self.root.after(0, self.set_status, " Detecting silence...", ORANGE)
        elif event == "segments":
            n_seg = extras[0] if extras else "?"
            self.root.after(0, self.set_status, f" Found {n_seg} active segment(s)", ACCENT)
        elif event == "cut":
            cur, total = extras[0], extras[1]
            self.root.after(0, self.set_status, f" Cutting segment {cur}/{total}...", ACCENT)
            self.root.after(0, self.set_progress, pct)
        elif event == "merge":
            self.root.after(0, self.set_status, " Merging segments...", ACCENT)
        elif event == "done":
            self.root.after(0, self.set_progress, 100)

    def _run_workers(self, params):
        import tempfile
        tmpdir_ctx = tempfile.TemporaryDirectory()
        tmpdir = tmpdir_ctx.name

        total_files = len(params["files"])
        all_cut_paths = []

        try:
            for idx, media_path in enumerate(params["files"]):
                base = params["base_name"] if total_files == 1 else f"{params['base_name']}_{idx + 1}"
                is_audio = is_audio_file(media_path)
                ext = os.path.splitext(media_path)[1].lower()

                # Detect
                silence_start_list, silence_end_list = detect_silence(
                    media_path, params["db"], params["min_dur"]
                )
                duration = get_duration(media_path)
                segments = build_segments(duration, silence_start_list, silence_end_list)

                if not segments:
                    self.root.after(0, lambda: self.set_status(
                        f" SKIP (no speech): {os.path.basename(media_path)}", ORANGE))
                    continue

                # Cut each segment
                part_paths = []
                for i, (start, end) in enumerate(segments):
                    part = os.path.join(tmpdir, f"p{idx}_{i:04d}{ext}")
                    if is_audio:
                        cmd = [FFMPEG_BIN, "-y", "-ss", str(start), "-to", str(end),
                               "-i", media_path, "-c:a", "copy", "-avoid_negative_ts", "make_zero", part]
                    else:
                        cmd = [FFMPEG_BIN, "-y", "-ss", str(start), "-to", str(end),
                               "-i", media_path,
                               "-c:v", "libx264", "-preset", "ultrafast", "-crf", "23",
                               "-c:a", "aac", "-b:a", "128k",
                               "-avoid_negative_ts", "make_zero", part]
                    subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                    part_paths.append(part)

                # Merge
                concat_file = os.path.join(tmpdir, f"concat_{idx}.txt")
                with open(concat_file, "w") as f:
                    for p in part_paths:
                        f.write(f"file '{p}'\n")

                out_path = os.path.join(params["output_dir"], base + ext)
                if is_audio:
                    merge_cmd = [FFMPEG_BIN, "-y", "-f", "concat", "-safe", "0",
                                 "-i", concat_file, "-c", "copy", out_path]
                else:
                    merge_cmd = [FFMPEG_BIN, "-y", "-f", "concat", "-safe", "0",
                                 "-i", concat_file, "-c:v", "libx264", "-preset", "ultrafast",
                                 "-c:a", "aac", "-b:a", "128k", out_path]
                subprocess.run(merge_cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                all_cut_paths.append(out_path)

                pct = int((idx + 1) / total_files * 100)
                self.root.after(0, self.set_progress, pct)
                self.root.after(0, lambda fn=os.path.basename(out_path), p=pct: (
                    self.set_status(f" OK: {fn} ({p}%)", GREEN),
                    self.set_progress(p),
                ))

            self.root.after(0, lambda: self.set_status(
                f" DONE  {len(all_cut_paths)} file processed!", GREEN))
            self.root.after(0, lambda: self.start_btn.config(state="normal"))
            if all_cut_paths:
                self.root.after(0, lambda: messagebox.showinfo(
                    "Selesai",
                    f"Proses selesai!\n{len(all_cut_paths)} file berhasil dipotong.\n\n" +
                    "\n".join(f" - {os.path.basename(p)}" for p in all_cut_paths[:10]) +
                    ("\n..." if len(all_cut_paths) > 10 else "")
                ))

        except Exception as e:
            self.root.after(0, lambda: (
                self.set_status(f" ERROR: {e}", RED),
                self.start_btn.config(state="normal"),
            ))
            messagebox.showerror("Error", str(e))
        finally:
            tmpdir_ctx.cleanup()

# ================== MAIN ==================
if __name__ == "__main__":
    root = tk.Tk()
    app = SilenceCutterApp(root)
    root.mainloop()
