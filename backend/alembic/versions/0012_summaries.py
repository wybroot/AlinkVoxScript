"""Summary templates, results and usage."""

from alembic import op

revision = "0012"
down_revision = "0011"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""CREATE TABLE summary_templates (
      id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
      name varchar(64) NOT NULL UNIQUE,
      prompt text NOT NULL,
      output_mode varchar(16) NOT NULL DEFAULT 'md'
        CHECK (output_mode IN ('md','structured')),
      is_builtin boolean NOT NULL DEFAULT false,
      updated_by uuid REFERENCES users(id) ON DELETE SET NULL,
      created_at timestamptz NOT NULL DEFAULT now(),
      updated_at timestamptz NOT NULL DEFAULT now()
    )""")
    op.execute("""INSERT INTO summary_templates (id,name,prompt,is_builtin) VALUES
    ('00000000-0000-4000-8000-000000000001','会议纪要',
    '请用 {{language}} 为《{{title}}》整理会议纪要，列出议题、决策和后续行动。
只依据原文，使用 Markdown。
{{transcript}}',true),
    ('00000000-0000-4000-8000-000000000002','待办提取','从《{{title}}》整理待办清单，注明责任人和期限，未提及的信息留空。
{{transcript}}',true),
    ('00000000-0000-4000-8000-000000000003','关键词','从《{{title}}》提取关键词，按重要程度列出并简要解释。
{{transcript}}',true)""")
    op.execute("""CREATE TABLE summaries (
      id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
      transcript_id uuid NOT NULL REFERENCES transcripts(id) ON DELETE CASCADE,
      template_id uuid REFERENCES summary_templates(id) ON DELETE SET NULL,
      template_snapshot text NOT NULL,
      status varchar(16) NOT NULL DEFAULT 'queued'
        CHECK (status IN ('queued','running','done','failed')),
      content_md text,
      structured jsonb,
      model varchar(128),
      tokens_in integer,
      tokens_out integer,
      created_by uuid REFERENCES users(id) ON DELETE SET NULL,
      created_at timestamptz NOT NULL DEFAULT now(),
      updated_at timestamptz NOT NULL DEFAULT now()
    )""")
    op.execute(
        "CREATE INDEX idx_summary_transcript ON summaries(transcript_id, created_at)"
    )


def downgrade() -> None:
    op.drop_table("summaries")
    op.drop_table("summary_templates")
