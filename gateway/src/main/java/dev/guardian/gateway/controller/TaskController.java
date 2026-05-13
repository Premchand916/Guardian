package dev.guardian.gateway.controller;

import org.springframework.http.HttpStatus;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;
import reactor.core.publisher.Mono;

import java.util.Map;

@RestController
@RequestMapping("/api/v1")
public class TaskController {

    @PostMapping("/tasks")
    public Mono<ResponseEntity<Map<String, String>>> submitTask(
            @RequestBody(required = false) Map<String, Object> body) {
        return Mono.just(ResponseEntity.status(HttpStatus.ACCEPTED)
                .body(Map.of("status", "accepted")));
    }
}
