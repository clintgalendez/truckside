// Progressive enhancement for the capture form: record a voice note in the browser and attach it
// to the form's file input, so the form still submits as plain multipart without this script.
(() => {
  const summary = document.getElementById("error-summary");
  if (summary) summary.focus();

  const input = document.getElementById("voice_note");
  const panel = document.getElementById("recorder");
  if (!input || !panel || !window.MediaRecorder || !navigator.mediaDevices?.getUserMedia) return;

  const button = panel.querySelector("button");
  const status = panel.querySelector("[role=status]");
  const preview = panel.querySelector("audio");
  const extensions = { "audio/webm": "webm", "audio/mp4": "m4a", "audio/ogg": "ogg" };
  let recorder = null;
  let startedAt = 0;
  panel.hidden = false;

  const setRecording = (recording) => {
    button.textContent = recording ? "Stop recording" : "Record again";
    button.setAttribute("aria-pressed", String(recording));
  };

  button.addEventListener("click", async () => {
    if (recorder?.state === "recording") {
      recorder.stop();
      return;
    }
    let stream;
    try {
      stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    } catch {
      status.textContent = "The microphone is not available. Choose a recording file instead.";
      return;
    }
    const mimeType = Object.keys(extensions).find((type) => MediaRecorder.isTypeSupported(type));
    const chunks = [];
    recorder = new MediaRecorder(stream, mimeType ? { mimeType } : undefined);
    recorder.addEventListener("dataavailable", (event) => chunks.push(event.data));
    recorder.addEventListener("stop", () => {
      stream.getTracks().forEach((track) => track.stop());
      const type = recorder.mimeType.split(";")[0];
      const file = new File(chunks, `voice-note.${extensions[type] ?? "webm"}`, { type });
      const files = new DataTransfer();
      files.items.add(file);
      input.files = files.files;
      if (preview.src) URL.revokeObjectURL(preview.src);
      preview.src = URL.createObjectURL(file);
      preview.hidden = false;
      setRecording(false);
      const seconds = Math.round((Date.now() - startedAt) / 1000);
      status.textContent = `Recorded ${seconds} seconds. It will be sent with the form.`;
    });
    recorder.start();
    startedAt = Date.now();
    setRecording(true);
    status.textContent = "Recording. Press Stop recording when you have finished.";
  });
})();
