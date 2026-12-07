{#
    TPC-H サンプルデータの販売分析の semantic view。
    marts（fct_orders・dim_customers）は件数・合計などの足せる量を持ち、指標の式・足し方・AI への指示はここで定義する。

    書き方の約束（理由は models/semantic/README.md）:
    - 識別子は英語の小文字。日本語は with synonyms と comment に書く
    - 指標の材料にする事実は private（*_raw）にし、AI には定義した指標の式を必ず通させる（材料の列を直接集計させない）
    - 指標に、同じ表の事実の式で使う列と同じ名前を付けない（循環参照で作成に失敗する）
    - 割合・平均は区分ごとに「合計どうしを割る」式で定義する（行ごとの値の平均にしない）
    - sample_values に顧客名などの個別の値を入れない（定義は誰でも読めるメタデータで、マスキングが効かない）
    - 検証済みの質問（ai_verified_queries）の SQL は {{ this }} で自分自身を指す。PR ごとのスキーマでも本番でも同じ定義で作れるようにするため
    - 文字列の中の ' は '' と書く

    本番のこの semantic view は CI/CD だけが作る。Semantic Studio の画面で直したいときは、
    scripts/semantic_view/sandbox.py でサンドボックスに複製して試し、scripts/semantic_view/pull.py でこのファイルに書き戻す
    （docs/semantic_view_ops.md）。
#}
{{ config(materialized='semantic_view') }}

tables (
    customers as {{ ref('dim_customers') }}
        primary key (customer_key)
        with synonyms = ('顧客', '取引先', '得意先')
        comment = '顧客 1 社が 1 行。国・地域・市場セグメントを持つ',
    orders as {{ ref('fct_orders') }}
        primary key (order_key)
        with synonyms = ('注文', '受注', 'オーダー')
        comment = '注文 1 件が 1 行。金額・数量は注文に含まれる明細の合計'
)

relationships (
    orders_to_customers as orders (customer_key) references customers
)

facts (
    private customers.customer_key_raw as customer_key
        comment = '顧客キー（材料）',
    private orders.order_key_raw as order_key
        comment = '注文キー（材料）',
    private orders.customer_key_raw as customer_key
        comment = '注文した顧客のキー（材料）',
    private orders.net_sales_amount_raw as net_sales_amount
        comment = '注文の純売上（材料）。明細の extended_price × (1 - discount) の合計',
    private orders.total_quantity_raw as total_quantity
        comment = '注文の数量（材料）。明細の quantity の合計',
    private orders.line_item_count_raw as line_item_count
        comment = '注文の明細行数（材料）'
)

dimensions (
    customers.customer_name as customer_name
        with synonyms = ('顧客名', '取引先名')
        comment = '顧客名。マスキングポリシーの対象で、権限の無いロールにはハッシュ値で見える',
    customers.region as region_name
        with synonyms = ('地域', 'リージョン', 'エリア')
        comment = '顧客の所在地域'
        sample_values ('AFRICA', 'AMERICA', 'ASIA', 'EUROPE', 'MIDDLE EAST'),
    customers.nation as nation_name
        with synonyms = ('国', '国名')
        comment = '顧客の所在国',
    customers.market_segment as market_segment
        with synonyms = ('市場セグメント', 'セグメント', '業種')
        comment = '顧客の市場セグメント'
        sample_values ('AUTOMOBILE', 'BUILDING', 'FURNITURE', 'HOUSEHOLD', 'MACHINERY'),
    orders.order_date as order_date
        with synonyms = ('注文日', '受注日')
        comment = '注文日',
    orders.order_month as order_month
        with synonyms = ('注文月', '月', '年月')
        comment = '注文日の月初日。月ごとに見るときに使う',
    orders.order_year as year(order_date)
        with synonyms = ('注文年', '年', '年度')
        comment = '注文日の年（西暦）。年ごとに見るときに使う',
    orders.status as case order_status
            when 'F' then '完了'
            when 'O' then '未完了'
            when 'P' then '一部完了'
        end
        with synonyms = ('注文ステータス', 'ステータス', '状態')
        comment = '注文のステータス。明細がすべて出荷済みなら完了、一部だけなら一部完了'
        sample_values ('完了', '未完了', '一部完了')
)

metrics (
    customers.customer_count
        as count(customers.customer_key_raw)
        with synonyms = ('顧客数', '登録顧客数')
        comment = '登録されている顧客の数（注文の有無を問わない）',
    orders.net_sales
        as sum(orders.net_sales_amount_raw)
        with synonyms = ('売上', '純売上', '売上高', '販売額')
        comment = '純売上。明細の extended_price × (1 - discount) の合計で、税を含まない。通貨は TPC-H の仮想の単位で、円ではない',
    orders.order_count
        as count(orders.order_key_raw)
        with synonyms = ('注文数', '注文件数', '受注件数')
        comment = '注文の件数',
    orders.ordering_customers
        as count(distinct orders.customer_key_raw)
        with synonyms = ('購入顧客数', '注文した顧客数', 'ユニーク顧客数')
        comment = '注文した顧客の数（重複を除く）。区分ごとに数え直すので、区分をまたいで足すと合計より多くなる',
    orders.total_units
        as sum(orders.total_quantity_raw)
        with synonyms = ('数量', '販売数量', '出荷数量')
        comment = '注文の数量の合計',
    orders.avg_order_value
        as sum(orders.net_sales_amount_raw) / nullif(count(orders.order_key_raw), 0)
        with synonyms = ('平均注文単価', '客単価', '注文あたりの売上')
        comment = '1 注文あたりの純売上。区分ごとに純売上の合計を注文数で割る（注文ごと・月ごとの値を平均しない）',
    orders.avg_line_items
        as sum(orders.line_item_count_raw) / nullif(count(orders.order_key_raw), 0)
        with synonyms = ('平均明細数', '注文あたりの明細数')
        comment = '1 注文あたりの明細行数'
)

comment = 'TPC-H サンプルデータの販売分析: 注文・純売上・顧客を、地域・国・市場セグメント・注文ステータス・注文日で見る'

ai_sql_generation '「売上」は純売上（orders.net_sales）を使う。金額は TPC-H の仮想の通貨単位で、円ではないことを添える。期間は注文日で絞り、年ごとに見るときは orders.order_year、月ごとに見るときは orders.order_month を区分に使う。複数の年や月にまたがる期間を聞かれたら、年や月ごとに分けて出す。平均注文単価は orders.avg_order_value を使い、注文ごと・月ごとの値を平均しない。購入顧客数（orders.ordering_customers）は区分をまたいで合計しない。上位を聞かれたら多い順に 10 件まで出す。結果は期間の昇順に並べる'

ai_question_categorization '利益・原価・仕入先・在庫・配送にかかった日数・返品に関する質問には、このデータでは答えられないと返す。近い列から推測しない'

ai_verified_queries (
    net_sales_by_region_month as (
        question '地域別・月別の純売上の推移'
        onboarding_question true
        sql 'select order_month, region, net_sales from semantic_view({{ this }} metrics orders.net_sales dimensions orders.order_month, customers.region) order by order_month, region'
    ),
    segment_summary_by_year as (
        question '市場セグメント別の、年ごとの注文数・購入顧客数・平均注文単価'
        onboarding_question true
        sql 'select order_year, market_segment, order_count, ordering_customers, avg_order_value from semantic_view({{ this }} metrics orders.order_count, orders.ordering_customers, orders.avg_order_value dimensions orders.order_year, customers.market_segment) order by order_year, market_segment'
    ),
    order_status_summary as (
        question '注文ステータス別の注文数と純売上'
        sql 'select status, order_count, net_sales from semantic_view({{ this }} metrics orders.order_count, orders.net_sales dimensions orders.status) order by order_count desc'
    )
)
