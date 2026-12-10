import specMarkdown from '../../docs/field-format.md?raw';

interface SpecDialogProps {
  onClose: () => void;
}

export default function SpecDialog({ onClose }: SpecDialogProps) {
  return (
    <div className="modal-backdrop" onClick={onClose} role="presentation">
      <div className="modal" role="dialog" aria-modal="true" aria-label="字段格式说明" onClick={(event) => event.stopPropagation()}>
        <div className="modal-header">
          <h2>同源字段格式说明（field-format-v1.0）</h2>
          <button type="button" onClick={onClose} aria-label="关闭字段格式说明">关闭</button>
        </div>
        <div className="modal-body">
          <pre className="spec-pre">{specMarkdown}</pre>
        </div>
      </div>
    </div>
  );
}
