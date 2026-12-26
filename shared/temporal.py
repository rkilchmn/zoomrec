"""Connect Zoomrec to Temporal and provision its namespaces on demand."""

from datetime import timedelta

from google.protobuf.duration_pb2 import Duration
from temporalio.api.enums.v1 import IndexedValueType
from temporalio.api.operatorservice.v1 import (
    AddSearchAttributesRequest,
    ListSearchAttributesRequest,
)
from temporalio.api.workflowservice.v1 import (
    DescribeNamespaceRequest,
    RegisterNamespaceRequest,
)
from temporalio.client import Client
from temporalio.service import RPCError, RPCStatusCode
from tenacity import (
    retry,
    retry_if_exception,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential,
)


from .constants import TEMPORAL_CLIENT_NAMESPACE, TEMPORAL_SERVER_NAMESPACE


SEARCH_ATTRIBUTES = {
    "Event": IndexedValueType.INDEXED_VALUE_TYPE_KEYWORD_LIST,
    "User_Login": IndexedValueType.INDEXED_VALUE_TYPE_KEYWORD,
    "Event_Start": IndexedValueType.INDEXED_VALUE_TYPE_DATETIME,
    "Event_Start_Instance": IndexedValueType.INDEXED_VALUE_TYPE_DATETIME,
    "Event_Filename": IndexedValueType.INDEXED_VALUE_TYPE_TEXT,
}


@retry(
    stop=stop_after_attempt(6),
    wait=wait_exponential(multiplier=1, max=5),
    retry=retry_if_exception(
        lambda error: isinstance(error, RPCError)
        and error.status in (
            RPCStatusCode.NOT_FOUND,
            RPCStatusCode.UNAVAILABLE,
            RPCStatusCode.ALREADY_EXISTS,
        )
    ),
    reraise=True,
)
async def _ensure_zoomrec_namespace(client: Client) -> None:
    namespace = client.namespace
    try:
        await client.workflow_service.describe_namespace(
            DescribeNamespaceRequest(namespace=namespace), retry=True,
        )
    except RPCError as error:
        if error.status != RPCStatusCode.NOT_FOUND:
            raise

        retention = Duration()
        retention.FromTimedelta(timedelta(days=1))
        try:
            await client.workflow_service.register_namespace(
                RegisterNamespaceRequest(
                    namespace=namespace,
                    workflow_execution_retention_period=retention,
                ),
                retry=True,
            )
        except RPCError as registration_error:
            if registration_error.status != RPCStatusCode.ALREADY_EXISTS:
                raise

    attributes = await client.operator_service.list_search_attributes(
        ListSearchAttributesRequest(namespace=namespace), retry=True,
    )
    missing = {}
    for name, expected_type in SEARCH_ATTRIBUTES.items():
        actual_type = attributes.custom_attributes.get(name)
        if actual_type is None:
            missing[name] = expected_type
        elif actual_type != expected_type:
            raise ValueError(
                f"Temporal search attribute {name!r} in {namespace!r} has type "
                f"{IndexedValueType.Name(actual_type)}, expected {IndexedValueType.Name(expected_type)}"
            )

    if missing:
        await client.operator_service.add_search_attributes(
            AddSearchAttributesRequest(namespace=namespace, search_attributes=missing),
            retry=True,
        )


async def get_temporal_client(temporal_server: str, namespace: str = "default"):
    """Connect to Temporal, provisioning the namespace for Zoomrec applications."""

    @retry(
        stop=stop_after_attempt(5),
        wait=wait_exponential(multiplier=1, min=2, max=30),
        retry=retry_if_exception_type(RuntimeError),
        reraise=True,
    )
    async def _connect_with_retry():
        return await Client.connect(temporal_server, namespace=namespace)

    try:
        client = await _connect_with_retry()
    except RuntimeError as error:
        if "connection refused" in str(error).lower():
            return None
        raise

    if namespace in (TEMPORAL_CLIENT_NAMESPACE, TEMPORAL_SERVER_NAMESPACE):
        await _ensure_zoomrec_namespace(client)
    return client
