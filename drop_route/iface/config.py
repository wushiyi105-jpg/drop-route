"""产品配置：文案、字段、样例和主题只在这里改。"""

PRODUCT = {
  "name": "Drop Route",
  "scope": "local",
  "slug": "drop-route",
  "pkg": "drop_route",
  "cn": "配送路线",
  "kicker": "站点、时段与实送回执",
  "headline": "这一队今天先到哪站，几点到。",
  "deck": "按容量和时段给站点排队；装不下或时段冲突的站不硬塞，写明原因交给负责人改期。",
  "action": "排定配送路线",
  "steps": [
    "导入站点与队伍",
    "按时段和容量排线",
    "登记实送或改期"
  ],
  "fields": [
    {
      "name": "stops",
      "label": "站点（stop,window,kg,priority）",
      "rows": 13
    },
    {
      "name": "teams",
      "label": "队伍（team,cap,start,end）",
      "rows": 4
    }
  ],
  "sample": {
    "stops": "stop,window,kg,priority\nS1,08:00-10:00,80,高\nS2,08:00-10:00,60,高\nS3,09:00-11:00,40,中\nS4,10:00-12:00,100,高\nS5,10:00-12:00,50,中\nS6,11:00-13:00,30,低\nS7,08:00-09:00,90,高\nS8,12:00-14:00,70,中\nS9,08:00-10:00,20,低\nS10,09:00-11:00,45,中\nS11,13:00-15:00,60,低\nS12,08:00-09:00,120,高",
    "teams": "team,cap,start,end\nT1,400,08:00,12:00\nT2,300,09:00,15:00"
  },
  "theme": {
    "bg": "#e9ece5",
    "surface": "#f9fbf4",
    "ink": "#253027",
    "muted": "#6b756a",
    "line": "#d1d8c8",
    "accent": "#3f6b35",
    "accent2": "#c07a28",
    "radius": "10px",
    "font": "system-ui, sans-serif",
    "serif": "Georgia, serif"
  },
  "layout": "matrix"
}
