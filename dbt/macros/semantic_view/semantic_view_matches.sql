{% test semantic_view_matches(model, metric, to, to_column, dimensions=[], to_dimensions=[], to_where=none) %}
{#
    semantic view の指標が、marts から直接集計した値と一致することを確かめる。
    指標の式（sum / count distinct / 割り算）や結合（relationships）が、marts の定義と食い違っていないかを見るために使う。
    semantic view は Semantic Studio の画面からも書き換えられるので、「指標の数字が正しいこと」はテストで守る。

    .yml での指定（semantic view のモデルに付ける）:
        data_tests:
          - semantic_view_matches:
              arguments:
                metric: orders.net_sales
                dimensions: [orders.order_month, customers.region]   # semantic view の区分
                to: ref('mart_sales_by_region')
                to_column: net_sales_amount
                to_dimensions: [order_month, region_name]             # dimensions と同じ順に対応する列
                to_where: "..."                                       # 比べる側の絞り込み（任意）

    dimensions を空にすると、区分を入れずに取った値（全体の合計）を比べる。
    片方にしか無い組み合わせは 0 として比べる。一致しない組み合わせを返す。

    SEMANTIC_VIEW(...) の中は metrics を dimensions より先に書く。
    dbt Fusion（dbt v2）の SQL パーサーが dimensions → metrics の順を解釈できないため（Snowflake はどちらの順でも受け付ける）。
#}
{#- SEMANTIC_VIEW(...) が返す列の名前は、指標・区分の名前から論理テーブル名（「orders.」など）を外したもの -#}
{%- set metric_name = metric.split('.')[-1] -%}
{%- set dimension_names = [] -%}
{%- for dimension in dimensions -%}
    {%- do dimension_names.append(dimension.split('.')[-1]) -%}
{%- endfor -%}
with semantic as (

    select *
    from semantic_view(
        {{ model }}
        metrics {{ metric }}
        {%- if dimensions %}
        dimensions {{ dimensions | join(', ') }}
        {%- endif %}
    )

),

expected as (

    select
        {%- for col in to_dimensions %}
        {{ col }} as {{ dimension_names[loop.index0] }},
        {%- endfor %}
        sum({{ to_column }}) as value
    from {{ to }}
    {%- if to_where %}
    where {{ to_where }}
    {%- endif %}
    {%- if to_dimensions %}
    group by {{ to_dimensions | join(', ') }}
    {%- endif %}

)

select
    {%- for col in dimension_names %}
    coalesce(s.{{ col }}, e.{{ col }}) as {{ col }},
    {%- endfor %}
    s.{{ metric_name }} as semantic_value,
    e.value as expected_value
from semantic as s
full outer join expected as e
    on {% for col in dimension_names %}s.{{ col }} = e.{{ col }} and {% endfor %}true
where coalesce(s.{{ metric_name }}, 0) <> coalesce(e.value, 0)
{% endtest %}
