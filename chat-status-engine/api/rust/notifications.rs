//! Vercel native Rust function (vercel_runtime 2.x): /api/notifications/{subscription,unsubscribe,enqueue,status}
use chat_status_engine::{config::Config, glue, notifications};
use vercel_runtime::{run, service_fn, Error, Request, Response, ResponseBody};

#[tokio::main]
async fn main() -> Result<(), Error> {
    run(service_fn(handler)).await
}

async fn handler(req: Request) -> Result<Response<ResponseBody>, Error> {
    let cfg = Config::from_env();
    glue::outgoing(notifications::serve(glue::incoming(req).await, &cfg, None).await)
}
