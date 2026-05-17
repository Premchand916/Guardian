package dev.guardian.gateway.controller;

import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.HttpStatus;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;
import org.springframework.web.reactive.function.client.WebClient;
import org.springframework.web.server.ServerWebExchange;
import reactor.core.publisher.Mono;

import java.util.HashMap;
import java.util.Map;

@RestController
@RequestMapping("/api/v1")
public class TaskController {

    private final WebClient webClient;

    public TaskController(
            WebClient.Builder webClientBuilder,
            @Value("${ORCHESTRATOR_URL:http://localhost:8001}") String orchestratorUrl) {
        this.webClient = webClientBuilder
                .baseUrl(orchestratorUrl)
                .build();
    }

    @PostMapping("/tasks")
    public Mono<ResponseEntity<Map>> submitTask(
            @RequestBody(required = false) Map<String, Object> body,
            ServerWebExchange exchange) {
        Map<String, Object> payload = new HashMap<>();
        if (body != null) {
            payload.putAll(body);
        }
        payload.putIfAbsent("tenant_id", exchange.getAttributeOrDefault("tenantId", "tenant-1"));

        return webClient.post()
                .uri("/tasks")
                .bodyValue(payload)
                .retrieve()
                .bodyToMono(Map.class)
                .map(response -> ResponseEntity.status(HttpStatus.ACCEPTED).body(response));
    }

    @GetMapping("/tasks/{id}")
    public Mono<ResponseEntity<Map>> getTask(@PathVariable String id) {
        return webClient.get()
                .uri("/tasks/{id}", id)
                .retrieve()
                .bodyToMono(Map.class)
                .map(ResponseEntity::ok);
    }

    @PostMapping("/tasks/{id}/approve")
    public Mono<ResponseEntity<Map>> approveTask(
            @PathVariable String id,
            @RequestBody Map<String, Object> body) {
        return webClient.post()
                .uri("/resume/{id}", id)
                .bodyValue(body)
                .retrieve()
                .bodyToMono(Map.class)
                .map(ResponseEntity::ok);
    }
}
