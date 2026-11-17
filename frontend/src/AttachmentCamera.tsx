import { useEffect, useRef, useState } from "react";
import { ArrowLeft, Camera } from "lucide-react";
import ComposerDrawer from "./ComposerDrawer";

export default function AttachmentCamera({
  onClose,
  onPhoto,
}: {
  onClose: () => void;
  onPhoto: (file: File) => void;
}) {
  const video = useRef<HTMLVideoElement>(null),
    live = useRef(true),
    taking = useRef(false);
  const [ready, setReady] = useState(false),
    [error, setError] = useState("");
  useEffect(() => {
    live.current = true;
    let closed = false,
      stream: MediaStream | undefined;
    async function start() {
      try {
        if (!navigator.mediaDevices?.getUserMedia) throw Error("unavailable");
        stream = await navigator.mediaDevices.getUserMedia({
          audio: false,
          video: {
            facingMode: { ideal: "environment" },
            width: { ideal: 1920 },
            height: { ideal: 1080 },
          },
        });
        if (closed || !video.current) {
          stream.getTracks().forEach((t) => t.stop());
          return;
        }
        video.current.srcObject = stream;
        await video.current.play();
        if (!closed) setReady(true);
      } catch (e) {
        if (!closed)
          setError(
            (e as Error).name === "NotAllowedError"
              ? "未获得相机权限"
              : "相机不可用",
          );
      }
    }
    void start();
    return () => {
      closed = true;
      live.current = false;
      stream?.getTracks().forEach((t) => t.stop());
    };
  }, []);
  function shoot() {
    const input = video.current;
    if (!input?.videoWidth || taking.current) return;
    const canvas = document.createElement("canvas");
    canvas.width = input.videoWidth;
    canvas.height = input.videoHeight;
    const ctx = canvas.getContext("2d");
    if (!ctx) {
      setError("拍摄失败");
      return;
    }
    taking.current = true;
    ctx.drawImage(input, 0, 0);
    canvas.toBlob(
      (blob) => {
        taking.current = false;
        if (!live.current) return;
        if (!blob) {
          setError("拍摄失败");
          return;
        }
        onPhoto(
          new File([blob], `拍照-${Date.now()}.jpg`, { type: "image/jpeg" }),
        );
      },
      "image/jpeg",
      0.9,
    );
  }
  return (
    <ComposerDrawer
      open
      onClose={onClose}
      title="拍照"
      className="attachment-fullpage"
      layerClassName="attachment-page-layer"
    >
      <header>
        <button onClick={onClose} aria-label="返回附件">
          <ArrowLeft />
        </button>
        <h2>拍照</h2>
      </header>
      {error ? (
        <p role="alert">{error}</p>
      ) : (
        <>
          <video autoPlay playsInline muted ref={video} />
          <button
            className="attachment-shutter"
            onClick={shoot}
            disabled={!ready}
            aria-label="拍摄"
          >
            <Camera />
          </button>
        </>
      )}
    </ComposerDrawer>
  );
}
