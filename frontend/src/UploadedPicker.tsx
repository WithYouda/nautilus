import { useId, useState } from "react";
import { ArrowLeft, Check, FileText, Search, X } from "lucide-react";
import {
  materialPreviewUrl,
  type MaterialKind,
  type MaterialVersion,
} from "./api";
import { attachmentName } from "./AttachmentSupport";
import ComposerDrawer from "./ComposerDrawer";

export default function UploadedPicker({
  kind,
  id,
  items,
  chosen,
  toggle,
  loading,
  busy,
  error,
  onClose,
  onAdd,
}: {
  kind: MaterialKind;
  id: string | null;
  items: MaterialVersion[];
  chosen: string[];
  toggle: (id: string) => void;
  loading: boolean;
  busy: boolean;
  error: string;
  onClose: () => void;
  onAdd: () => void;
}) {
  const [filter, setFilter] = useState("全部"),
    [query, setQuery] = useState(""),
    [search, setSearch] = useState(false);
  const uid = useId(),
    today = new Date(),
    yesterday = new Date();
  yesterday.setDate(today.getDate() - 1);
  const groups = new Map<string, MaterialVersion[]>();
  for (const item of items) {
    if (
      filter !== "全部" &&
      (filter === "图片") !== (item.attachment?.kind === "image")
    )
      continue;
    if (
      !attachmentName(item)
        .toLocaleLowerCase()
        .includes(query.trim().toLocaleLowerCase())
    )
      continue;
    const date = new Date(item.created_at);
    const day =
      date.toDateString() === today.toDateString()
        ? "今天"
        : date.toDateString() === yesterday.toDateString()
          ? "昨天"
          : date.toLocaleDateString("zh-CN");
    if (!groups.has(day)) groups.set(day, []);
    groups.get(day)!.push(item);
  }
  return (
    <ComposerDrawer
      open
      onClose={onClose}
      title="已上传"
      className="attachment-fullpage"
      layerClassName="attachment-page-layer"
    >
      <header>
        <button aria-label="返回附件" onClick={onClose}>
          <ArrowLeft />
        </button>
        {search ? (
          <input
            autoFocus
            type="search"
            aria-label="搜索已上传"
            placeholder="搜索名称"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
          />
        ) : (
          <h2>已上传</h2>
        )}
        <button
          aria-label={search ? "收起搜索" : "搜索"}
          onClick={() => {
            setSearch(!search);
            setQuery("");
          }}
        >
          {search ? <X /> : <Search />}
        </button>
      </header>
      <div className="upload-filters">
        {["全部", "图片", "文件"].map((f) => (
          <button
            key={f}
            aria-pressed={filter === f}
            onClick={() => setFilter(f)}
          >
            {f}
          </button>
        ))}
      </div>
      <div className="uploaded-scroll">
        {loading ? (
          <p role="status">正在读取…</p>
        ) : !groups.size ? (
          <p>{items.length ? "没有匹配的附件" : "还没有已上传的附件"}</p>
        ) : (
          [...groups].map(([day, rows]) => (
            <section key={day}>
              <h3>{day}</h3>
              <div
                className={
                  filter === "图片" ? "uploaded-grid" : "uploaded-list"
                }
              >
                {rows.map((item) => {
                  const name = attachmentName(item),
                    bytes = item.original?.bytes,
                    ext = name.includes(".")
                      ? name.split(".").at(-1)?.toUpperCase()
                      : "文件";
                  const size =
                    bytes === undefined
                      ? ""
                      : bytes >= 1048576
                        ? ` · ${(bytes / 1048576).toFixed(1)} MB`
                        : ` · ${Math.max(1, Math.round(bytes / 1024))} KB`;
                  const checked = chosen.includes(item.id);
                  return (
                    <label
                      key={item.id}
                      className="uploaded-item"
                      htmlFor={uid + item.id}
                    >
                      <input
                        id={uid + item.id}
                        type="checkbox"
                        disabled={busy}
                        checked={checked}
                        aria-label={name}
                        onChange={() => toggle(item.id)}
                      />
                      {id && item.attachment?.kind === "image" ? (
                        <img
                          loading="lazy"
                          src={materialPreviewUrl(kind, id, item.id)}
                          alt=""
                        />
                      ) : (
                        <span className="uploaded-doc">
                          <FileText />
                        </span>
                      )}
                      {filter !== "图片" && (
                        <span className="uploaded-copy">
                          <strong>{name}</strong>
                          <small>
                            {ext}
                            {size}
                          </small>
                        </span>
                      )}
                      <span className="uploaded-check" aria-hidden="true">
                        {checked && <Check size={13} />}
                      </span>
                    </label>
                  );
                })}
              </div>
            </section>
          ))
        )}
      </div>
      {error && <p role="alert">{error}</p>}
      <footer>
        <span>已选 {chosen.length} 项</span>
        <button disabled={busy || loading || !chosen.length} onClick={onAdd}>
          {busy ? "添加中…" : "添加"}
        </button>
      </footer>
    </ComposerDrawer>
  );
}
