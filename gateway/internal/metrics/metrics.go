// Package metrics 提供最小的 Prometheus 文本格式端点。
//
// 不引入 client_golang：网关只需要"按状态码计数"，文本暴露格式本身就是几行拼接。
// 检索/闸门/成本这类业务指标在 Query 服务侧（Python 用 prometheus_client），
// 网关通过 /metrics/query 代理出去，Prometheus 仍然只需要一个抓取目标。
package metrics

import (
	"fmt"
	"sort"
	"strings"
	"sync"
)

// Counters 汇总网关侧请求指标。
type Counters struct {
	mu       sync.Mutex
	byStatus map[int]int
	total    int
}

// New 创建计数器。
func New() *Counters {
	return &Counters{byStatus: make(map[int]int)}
}

// Observe 记录一次请求的响应状态码。
func (c *Counters) Observe(status int) {
	c.mu.Lock()
	defer c.mu.Unlock()
	c.total++
	c.byStatus[status]++
}

// Render 输出 Prometheus 文本暴露格式。
func (c *Counters) Render() string {
	c.mu.Lock()
	defer c.mu.Unlock()

	var b strings.Builder
	b.WriteString("# HELP tracerag_gateway_requests_total 网关处理的请求数（按状态码）\n")
	b.WriteString("# TYPE tracerag_gateway_requests_total counter\n")
	statuses := make([]int, 0, len(c.byStatus))
	for status := range c.byStatus {
		statuses = append(statuses, status)
	}
	sort.Ints(statuses)
	if len(statuses) == 0 {
		b.WriteString("tracerag_gateway_requests_total{status=\"0\"} 0\n")
	}
	for _, status := range statuses {
		fmt.Fprintf(
			&b,
			"tracerag_gateway_requests_total{status=\"%d\"} %d\n",
			status,
			c.byStatus[status],
		)
	}

	b.WriteString("# HELP tracerag_gateway_requests_all 累计进入网关的请求数\n")
	b.WriteString("# TYPE tracerag_gateway_requests_all counter\n")
	fmt.Fprintf(&b, "tracerag_gateway_requests_all %d\n", c.total)
	return b.String()
}
